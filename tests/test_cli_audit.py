"""`rudra audit` reads the permission log back by run (OPEN-215).

The report itself is tested in test_permissions_audit_report.py; these tests
pin which run the command picks, what it prints when there is nothing to
show, and its exit codes.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rudra.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _audit_is_registered():
    """A safety rail, not style. Until `audit` is registered,
    TaskOrCommandGroup reads an unknown first word as a task prompt, so
    `rudra audit -d X` would start a real agent run. Fail before invoking."""
    from typer.main import get_command

    assert "audit" in get_command(app).commands, "rudra audit is not registered"


def _line(
    decision: str,
    tool: str,
    arg: str | None,
    *,
    source: str,
    rule: str | None = None,
    mode: str = "ask",
    run: str | None = "r1",
    ts: str = "2026-12-27T14:03:00.000000Z",
) -> str:
    entry = {
        "ts": ts,
        "tool": tool,
        "arg": arg,
        "rule": rule,
        "mode": mode,
        "decision": decision,
        "source": source,
    }
    if run is not None:
        entry["run"] = run
    return json.dumps(entry)


def _log(project: Path, lines: list[str]) -> None:
    logs = project / ".rudra" / "run" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "permissions.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _audit(project, *args):
    return runner.invoke(app, ["audit", "--project-dir", str(project), *args])


def _wider_than_the_console() -> str:
    """A refused command longer than the console `rudra audit` prints on.

    The OPEN-246 replay's command: the project's own mypy under a path that
    holds an apostrophe, shell-quoted as `shell/runner.py` records it, with
    the path padded past the console's width. CliRunner's console is 80
    columns only because pytest's fd capture leaves no terminal for Rich to
    measure; an exported COLUMNS makes it wider. The pad keeps the command
    longer than whatever width the console has.
    """
    from rudra.cli import console

    python = f"/home/you/it's mine/{'deep/' * (console.width // 5)}.venv/bin/python"
    argv = [python, "-m", "mypy", "--ignore-missing-imports", "--explicit-package-bases", "."]
    command = shlex.join(argv)
    assert len(command) > console.width
    return command


def _three_groups(project):
    _log(
        project,
        [
            _line("deny", "write_file", ".env", source="deny", rule="write_file:.env", run="r1"),
            _line("reject", "execute", "git push origin main", source="prompt", run="r2"),
            _line(
                "allow", "execute", "pytest -q", source="allow", rule="execute:pytest*", run=None
            ),
        ],
    )


def test_bare_audit_shows_the_last_run_only(tmp_path):
    _three_groups(tmp_path)
    result = _audit(tmp_path)
    assert result.exit_code == 0
    assert "Last run r2" in result.output
    assert "You rejected (1)" in result.output
    assert ".env" not in result.output
    assert "1 decision not tied to a run" in result.output


def test_run_selects_one_run(tmp_path):
    _three_groups(tmp_path)
    result = _audit(tmp_path, "--run", "r1")
    assert result.exit_code == 0
    assert "Run r1" in result.output
    assert ".env" in result.output
    assert "git push" not in result.output


def test_all_shows_every_run_then_the_lines_with_no_run(tmp_path):
    _three_groups(tmp_path)
    out = _audit(tmp_path, "--all").output
    assert out.index("Run r1") < out.index("Run r2") < out.index("Not tied to a run")


def test_an_unknown_run_lists_the_ten_newest(tmp_path):
    _log(
        tmp_path,
        [_line("allow", "execute", "x", source="allow", run=f"run-{i:02d}") for i in range(1, 13)],
    )
    result = _audit(tmp_path, "--run", "nope")
    assert result.exit_code == 1
    assert "No decisions recorded for run" in result.output
    assert "run-12" in result.output and "run-03" in result.output
    assert "run-02" not in result.output and "run-01" not in result.output


def test_a_missing_log_says_so_and_creates_nothing(tmp_path):
    result = _audit(tmp_path)
    assert result.exit_code == 0
    assert "No permission decisions recorded" in result.output
    assert not (tmp_path / ".rudra").exists()


def test_a_log_with_no_run_ids_points_at_all(tmp_path):
    _log(tmp_path, [_line("deny", "execute", "x", source="deny", rule="execute:x", run=None)])
    result = _audit(tmp_path)
    assert result.exit_code == 0
    # The sentence holds the tmp path, longer than the 80-column console, and
    # audit writes each line whole (OPEN-246), so it is one line of output.
    log = tmp_path.resolve() / ".rudra" / "run" / "logs" / "permissions.jsonl"
    assert f"No decision in {log} is tied to a run yet." in result.output.splitlines()


def test_a_corrupt_line_is_counted_not_fatal(tmp_path):
    _log(tmp_path, [_line("allow", "execute", "x", source="allow", run="r1"), "{bad"])
    result = _audit(tmp_path)
    assert result.exit_code == 0
    assert "1 line could not be read" in result.output


def test_run_and_all_together_is_a_usage_error(tmp_path):
    assert _audit(tmp_path, "--run", "r1", "--all").exit_code == 2


def test_emoji_codes_print_as_written(tmp_path):
    """The CLI console has emoji on, and escape() leaves `:name:` alone."""
    arg = 'git commit -m ":sparkles: add" && python -c "print(x[1:100:2])"'
    _log(tmp_path, [_line("reject", "execute", arg, source="prompt", run="r1")])
    output = " ".join(_audit(tmp_path).output.split())
    assert ":sparkles:" in output and "[1:100:2]" in output
    assert "\u2728" not in output and "\U0001f4af" not in output


# OPEN-236: the command's own lines print recorded and typed text as given,
# and never crash on it (spec: "never a crash").


def test_an_unknown_run_lists_a_recorded_id_holding_a_lone_surrogate(tmp_path):
    """Only a tampered log holds one; json.dumps writes it as `\\ud83d`."""
    _log(tmp_path, [_line("reject", "execute", "x", source="prompt", run="r\ud83d")])
    result = _audit(tmp_path, "--run", "nope")
    assert isinstance(result.exception, SystemExit), result.exception
    assert result.exit_code == 1
    assert "Recent runs: r\\ud83d" in result.output


def test_a_typed_run_id_that_is_not_utf8_is_shown_not_crashed_on(tmp_path):
    """Python decodes argv with surrogateescape: `--run $'r\\xff'` is `r\\udcff`."""
    _log(tmp_path, [_line("reject", "execute", "x", source="prompt", run="r1")])
    result = _audit(tmp_path, "--run", "r\udcff")
    assert isinstance(result.exception, SystemExit), result.exception
    assert result.exit_code == 1
    assert "No decisions recorded for run r\\udcff" in result.output


def test_the_log_path_prints_as_written(tmp_path):
    """`q\\[1]` is one directory on POSIX and two on Windows; both spell `\\[`."""
    project = tmp_path / "q\\[1]"
    project.mkdir(parents=True)
    # The line is longer than the 80-column console; audit writes it whole
    # (OPEN-246), so the path is never broken by a newline.
    log = project.resolve() / ".rudra" / "run" / "logs" / "permissions.jsonl"
    assert f"No permission decisions recorded in {log}" in _audit(project).output.splitlines()


def test_an_unreadable_log_prints_the_error_as_written(tmp_path):
    project = tmp_path / "q\\[1]"
    log = project / ".rudra" / "run" / "logs" / "permissions.jsonl"
    log.mkdir(parents=True)  # a directory: reading it raises an OSError
    try:
        log.read_text(encoding="utf-8")
    except OSError as exc:
        want = str(exc)
    result = _audit(project)
    assert result.exit_code == 1
    assert "".join(want.split()) in "".join(result.output.split())


# OPEN-246: a command copied from `rudra audit` must carry no line break. Rich
# wrapped a long row with a real newline, and a copy holding one is a TOML
# parse error in a "..." string and a rule that matches nothing in '''...'''.


def test_a_blocked_command_longer_than_the_console_prints_on_one_line(tmp_path):
    command = _wider_than_the_console()
    _log(tmp_path, [_line("deny", "execute", command, source="auto-shell", mode="auto")])
    result = _audit(tmp_path)
    assert result.exit_code == 0
    rows = [line for line in result.output.splitlines() if command in line]
    assert len(rows) == 1, result.output
    assert rows[0].endswith("blocked: --auto runs no commands without --allow-shell")


def test_a_rejected_command_longer_than_the_console_prints_on_one_line(tmp_path):
    command = _wider_than_the_console()
    _log(tmp_path, [_line("reject", "execute", command, source="prompt")])
    result = _audit(tmp_path)
    assert result.exit_code == 0
    rows = [line for line in result.output.splitlines() if command in line]
    assert len(rows) == 1, result.output
    assert rows[0].endswith(f"  execute  {command}")
