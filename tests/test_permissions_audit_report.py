"""The permission log, read back by run (OPEN-215).

`permissions/audit_report.py` is pure: these tests write a JSONL file by hand
and read the Rich lines it renders, with no CLI in between.
"""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from rich.console import Console

from rudra.permissions.audit_report import (
    AuditRecord,
    blocked_reason,
    last_run_id,
    read_records,
    render_run,
    run_ids,
)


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


def _write(tmp_path: Path, lines: list[str | bytes]) -> Path:
    path = tmp_path / "permissions.jsonl"
    raw = [line if isinstance(line, bytes) else line.encode("utf-8") for line in lines]
    path.write_bytes(b"\n".join(raw))
    return path


def _plain(lines: list[str]) -> str:
    console = Console(file=io.StringIO(), width=1000, color_system=None)
    for line in lines:
        console.print(line, emoji=False)  # as cli.py::audit_command prints
    return console.file.getvalue()


def _local(ts_hhmm_utc: tuple[int, int]) -> str:
    h, m = ts_hhmm_utc
    return datetime(2026, 12, 27, h, m, tzinfo=timezone.utc).astimezone().strftime("%H:%M")


def test_records_land_in_their_sections_and_allows_are_counted_per_tool(tmp_path):
    path = _write(
        tmp_path,
        [
            _line("deny", "write_file", ".env", source="deny", rule="write_file:.env"),
            _line(
                "deny",
                "execute",
                "rm -rf build/",
                source="floor",
                rule="<floor:catastrophic-command>",
                ts="2026-12-27T14:05:00Z",
            ),
            _line("reject", "execute", "git push origin main", source="prompt"),
            _line("approve", "write_file", "a.py", source="prompt"),
            *[_line("allow", "execute", "pytest -q", source="allow", rule="execute:pytest*")] * 3,
            _line("allow", "write_file", "b.py", source="mode-default"),
            _line("allow", "git_diff", None, source="wrapped-execute"),
        ],
    )
    records, unreadable = read_records(path)
    text = _plain(render_run("r1", records, last=True))
    first = text.splitlines()[0]
    assert first.startswith("Last run r1 · ")
    assert first.endswith("· mode ask · 9 decisions")
    assert unreadable == 0
    assert "Blocked (2)" in text
    assert "You rejected (1)" in text
    assert "You approved (1)   write_file 1" in text
    assert "Allowed (5)   execute 3 · git_diff 1 · write_file 1" in text
    assert "blocked by your rule: deny write_file:.env" in text
    assert "blocked by built-in rule: catastrophic-command" in text
    assert f"{_local((14, 5))}  execute" in text
    assert "git push origin main" in text
    assert "a.py" not in text  # an approval is counted, not listed


CASES = [
    ("deny", "write_file:.env", "ask", "blocked by your rule: deny write_file:.env"),
    ("floor", "<floor:git-dir>", "auto", "blocked by built-in rule: git-dir"),
    (
        "floor-disabled",
        "<floor:git-dir>",
        "plan",
        "blocked by the mode default (built-in rule git-dir is switched off)",
    ),
    (
        "fail-closed",
        "<unresolvable-path>",
        "auto",
        "blocked: the file path was missing or could not be resolved",
    ),
    (
        "auto-shell",
        "<auto:shell-not-opted-in>",
        "auto",
        "blocked: --auto runs no commands without --allow-shell",
    ),
    (
        "auto-mcp",
        "<auto:mcp-not-opted-in>",
        "auto",
        "blocked: --auto calls no MCP tools without --allow-mcp",
    ),
    ("mode-default", None, "plan", "blocked: plan mode changes nothing"),
    ("mode-default", None, "ask", "blocked: this tool has no approval prompt"),
    ("something-new", "x", "ask", "blocked (source something-new, rule x)"),
]


@pytest.mark.parametrize(("source", "rule", "mode", "label"), CASES)
def test_a_blocked_call_says_why(source, rule, mode, label):
    record = AuditRecord(
        ts="",
        tool="write_file",
        arg=".env",
        rule=rule,
        mode=mode,
        decision="deny",
        source=source,
        run="r1",
    )
    assert blocked_reason(record) == label


def test_every_labelled_source_is_one_the_gate_records():
    from tests.test_docs_permission_examples import _recordable_sources

    assert {case[0] for case in CASES} - {"something-new"} <= _recordable_sources()


def test_the_last_run_is_the_last_line_that_carries_a_run(tmp_path):
    path = _write(
        tmp_path,
        [
            _line("allow", "execute", "a", source="allow", run="r1"),
            _line("allow", "execute", "b", source="allow", run="r2"),
            _line("allow", "execute", "c", source="allow", run="r1"),
            _line("deny", "execute", "d", source="deny", rule="execute:d", run=None),
        ],
    )
    records, _ = read_records(path)
    assert run_ids(records) == ["r1", "r2"]
    assert last_run_id(records) == "r1"
    assert last_run_id([r for r in records if r.run is None]) is None


def test_lines_that_are_not_decisions_are_skipped_and_counted(tmp_path):
    path = _write(
        tmp_path,
        [
            _line("allow", "execute", "a", source="allow"),
            "{not json",
            "[]",
            "null",
            '{"tool": "x"}',
            '{"tool": "x", "decision": "maybe"}',
            b"\xff\xfe",
            "",
            _line("deny", "execute", "b", source="deny", rule="execute:b"),
        ],
    )
    records, unreadable = read_records(path)
    assert [r.arg for r in records] == ["a", "b"]
    assert unreadable == 6  # the blank line is not counted


def test_a_missing_log_reads_as_empty(tmp_path):
    assert read_records(tmp_path / "permissions.jsonl") == ([], 0)


def test_a_field_of_the_wrong_type_does_not_lose_the_line(tmp_path):
    path = _write(
        tmp_path,
        [
            '{"ts": 5, "tool": "write_file", "arg": 7, "rule": null, "mode": "ask",'
            ' "decision": "deny", "source": "deny", "run": 3}'
        ],
    )
    (record,), unreadable = read_records(path)
    assert (record.ts, record.arg, record.run, unreadable) == ("", None, None, 0)
    text = _plain(render_run(None, [record]))
    assert "--:--" in text
    assert "—" in text


def test_a_hostile_arg_prints_as_one_line_of_text(tmp_path):
    arg = "echo [red]x[/red] \x1b[2J done\nsecond line"
    path = _write(tmp_path, [_line("deny", "execute", arg, source="deny", rule="execute:echo*")])
    records, _ = read_records(path)
    text = _plain(render_run("r1", records))
    assert "\x1b" not in text
    assert "\\x1b[2J" in text
    assert "[red]x[/red]" in text
    assert "done second line" in text


def test_blocked_reasons_line_up_unless_an_arg_is_long(tmp_path):
    """The spec's sketch aligns the reason column. An arg over 40 characters
    is not padded to, so one heredoc command cannot push every reason off
    the screen."""
    long_arg = "x" * 41
    path = _write(
        tmp_path,
        [
            _line("deny", "write_file", ".env", source="deny", rule="write_file:.env"),
            _line("deny", "execute", "rm -rf build/", source="floor", rule="<floor:git-dir>"),
            _line("deny", "execute", long_arg, source="deny", rule="execute:x*"),
        ],
    )
    records, _ = read_records(path)
    rows = [line for line in _plain(render_run("r1", records)).splitlines() if "blocked" in line]
    starts = [row.index("blocked") for row in rows]
    assert starts[0] == starts[1]
    assert rows[2].index(long_arg) + len(long_arg) + 2 == starts[2]


def test_a_lone_surrogate_the_gate_recorded_can_still_be_printed(tmp_path):
    """The gate itself writes this line: a model's `file_path` holding a lone
    surrogate is refused fail-closed, and json.dumps writes it as `\\ud83d`."""
    from rudra.permissions.audit import AuditLog
    from rudra.permissions.rules import Decision

    path = tmp_path / "permissions.jsonl"
    AuditLog(path, run_id="r1").record(
        "write_file",
        "a\ud83d.py",
        Decision("deny", "<unresolvable-path>", "fail-closed"),
        mode="auto",
        outcome="deny",
    )
    records, _ = read_records(path)
    text = "\n".join(line.plain for line in render_run("r1", records))
    text.encode("utf-8")  # raised UnicodeEncodeError
    assert "a\\ud83d.py" in text


def test_a_trailing_backslash_prints_once(tmp_path):
    long_arg = "type " + "y" * 40 + "\\"
    path = _write(
        tmp_path,
        [
            _line("reject", "execute", "dir C:\\Users\\", source="prompt"),
            _line("deny", "execute", "dir D:\\", source="deny", rule="execute:dir*\\"),
            _line("deny", "execute", long_arg, source="deny", rule="execute:type*"),
        ],
    )
    records, _ = read_records(path)
    text = _plain(render_run("r1", records))
    rows = text.splitlines()
    assert any(row.endswith("  dir C:\\Users\\") for row in rows), rows
    assert "deny execute:dir*\\" in text and "[/dim]" not in text
    assert f"{long_arg}  blocked" in text
    assert "\\\\" not in text


# OPEN-236: recorded text must print exactly as recorded. Rich's markup parser
# turns every `\[` in plain text into `[` (rich/markup.py:156) while
# `escape` protects only tag-shaped text, so no escaping of markup is an
# exact inverse of the parser. These pin the cases that misprinted.


def _rejected_rows(arg: str) -> list[str]:
    record = AuditRecord(
        ts="", tool="execute", arg=arg, rule=None, mode="ask",
        decision="reject", source="prompt", run="r1",
    )  # fmt: skip
    return _plain(render_run("r1", [record])).splitlines()


@pytest.mark.parametrize(
    "arg",
    ["grep -E '\\[0-9]+' app.log", "sed 's/\\[@x//' f", "echo \\\\[red]x"],
)
def test_a_backslash_before_a_bracket_prints_as_recorded(arg):
    assert f"  --:--  execute  {arg}" in _rejected_rows(arg)


@pytest.mark.parametrize("rule", ["execute:dir*\\\\", "execute:dir*\\\\\\"])
def test_a_rule_ending_in_several_backslashes_prints_as_recorded(rule):
    record = AuditRecord(
        ts="", tool="execute", arg="dir a", rule=rule, mode="ask",
        decision="deny", source="deny", run="r1",
    )  # fmt: skip
    rows = _plain(render_run("r1", [record])).splitlines()
    assert f"  --:--  execute  dir a  blocked by your rule: deny {rule}" in rows


def test_recorded_text_prints_as_recorded_in_every_field():
    """fuzz.py's property (scripts/evidence/open236-...), seeded and smaller.

    Printed through a console with markup, emoji and highlighting all on, so
    the lines cannot depend on how a caller prints them.
    """
    import random

    alphabet = ["\\", "\\", "[", "]", "/", "@", "#", ":", "=", "a", "b", "x", " "]
    rng = random.Random(236)
    wrong = []
    for _ in range(1500):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 12))).strip() or "a"
        base = dict(ts="", tool="execute", arg=s, rule=s, mode="ask", source="deny", run=s)
        records = [
            AuditRecord(**base, decision="deny"),
            AuditRecord(**{**base, "source": "prompt"}, decision="reject"),
            AuditRecord(**base, decision="allow"),
        ]
        console = Console(file=io.StringIO(), width=10_000, color_system=None)
        for line in render_run(s, records):
            console.print(line)
        rows = [row.rstrip() for row in console.file.getvalue().split("\n")]
        want = [
            f"Run {s} · time unknown · mode ask · 3 decisions",
            f"  --:--  execute  {s}  blocked by your rule: deny {s}",
            f"  --:--  execute  {s}",
        ]
        if not all(line in rows for line in want):
            wrong.append(s)
    assert wrong == [], f"{len(wrong)} of 1500 misprint, e.g. {wrong[:3]!r}"
