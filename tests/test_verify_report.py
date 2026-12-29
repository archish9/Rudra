"""Rendering, the verdict line, and the exit-code contract."""

from __future__ import annotations

import json
from io import StringIO

import pytest
from rich.console import Console

from rudra.verify.report import exit_code, render, to_dict, verdict_line
from rudra.verify.result import (
    DENIED,
    FAILED,
    MISSING_TOOL,
    NOT_APPLICABLE,
    PASSED,
    Finding,
    StageResult,
    VerifyReport,
)


def stage(name, outcome, *, blocking=True, escalate=False, **kwargs):
    return StageResult(name=name, outcome=outcome, blocking=blocking, escalate=escalate, **kwargs)


def test_a_clean_run_exits_zero():
    report = VerifyReport.from_stages([stage("syntax", PASSED), stage("test", PASSED)])
    assert exit_code(report) == 0


def test_a_blocking_failure_exits_one():
    report = VerifyReport.from_stages([stage("typecheck", FAILED)])
    assert exit_code(report) == 1


def test_an_escalation_exits_two():
    # 2 already means "the environment is wrong, not your code" in this CLI.
    report = VerifyReport.from_stages([stage("typecheck", MISSING_TOOL, escalate=True)])
    assert exit_code(report) == 2
    report = VerifyReport.from_stages([stage("test", DENIED, escalate=True)])
    assert exit_code(report) == 2


def test_the_verdict_never_says_a_bare_passed():
    report = VerifyReport.from_stages(
        [
            stage("syntax", PASSED),
            stage("lint", PASSED, blocking=False),
            stage("typecheck", NOT_APPLICABLE, detail="plain JavaScript project"),
            stage("test", NOT_APPLICABLE, detail="no tests were collected"),
            stage("stubs", PASSED),
        ]
    )
    line = verdict_line(report)
    assert line.startswith("passed")
    assert "2 of 5 stages did not run" in line
    assert "plain JavaScript project" in line
    assert "no tests were collected" in line


def test_a_fully_clean_verdict_says_so_plainly():
    report = VerifyReport.from_stages(
        [
            stage(name, PASSED, blocking=name != "lint")
            for name in ("syntax", "lint", "typecheck", "test", "stubs")
        ]
    )
    assert verdict_line(report) == "passed — all 5 stages ran clean"


def test_an_advisory_failure_is_named_in_the_verdict():
    """CR-E9: a non-blocking FAILED stage counted as clean, so the verdict
    heading verify.log read "all 5 stages ran clean" over a lint stage
    reporting 12 problems. The stage must be named, and its detail carried."""
    report = VerifyReport.from_stages(
        [
            stage("syntax", PASSED),
            stage("lint", PASSED, blocking=False),
            stage(
                "typecheck",
                FAILED,
                blocking=False,
                detail="Rudra's bundled mypy; project dependencies are not resolved",
            ),
            stage("test", PASSED),
            stage("stubs", PASSED),
        ]
    )
    line = verdict_line(report)
    assert line == (
        "passed — typecheck (Rudra's bundled mypy; project dependencies are "
        "not resolved) failed (advisory)"
    )


def test_an_advisory_failure_with_no_detail_carries_no_empty_brackets():
    """OPEN-51. The parenthetical was unconditional, so a stage with no
    detail headed verify.log as `lint ()` -- which reads as a truncation
    bug rather than as "no detail". Run b593a6137c64's lint stage failed
    with three E712 findings and an empty detail.

    CR-E9 is why this sentence exists at all: only the empty bracket goes,
    the stage is still named.
    """
    report = VerifyReport.from_stages(
        [
            stage("syntax", PASSED),
            stage("lint", FAILED, blocking=False),
            stage("typecheck", PASSED),
            stage("test", PASSED),
            stage("stubs", PASSED),
        ]
    )
    assert verdict_line(report) == "passed — lint failed (advisory)"


def test_a_failed_verdict_names_the_blocker():
    report = VerifyReport.from_stages([stage("syntax", PASSED), stage("typecheck", FAILED)])
    assert verdict_line(report).startswith("failed — typecheck")


def test_the_docs_anchor_reaches_the_verdict():
    report = VerifyReport.from_stages(
        [
            stage(
                "typecheck",
                MISSING_TOOL,
                escalate=True,
                detail="node_modules/.bin/tsc is absent",
                docs_anchor="Documentation/10-verification.md#typescript",
            )
        ]
    )
    assert "Documentation/10-verification.md#typescript" in verdict_line(report)


def test_to_dict_is_json_serialisable_and_complete():
    report = VerifyReport.from_stages(
        [
            stage("syntax", PASSED, detail="1 file parsed"),
            stage(
                "stubs",
                FAILED,
                findings=(Finding("a.py", 3, "handler: function body is a bare `pass`"),),
            ),
        ]
    )
    payload = to_dict(report)
    json.dumps(payload)
    assert payload["passed"] is False
    assert payload["escalate"] is False
    assert payload["blocker"] == "stubs"
    assert payload["stages"][1]["findings"][0]["line"] == 3
    assert [entry["name"] for entry in payload["stages"]] == ["syntax", "stubs"]


def test_render_marks_stages_that_never_ran():
    report = VerifyReport.from_stages([stage("syntax", PASSED), stage("typecheck", FAILED)])
    console = Console(record=True, width=100)
    render(report, console)
    text = console.export_text()
    assert "not run" in text
    assert "stopped at typecheck" in text


def test_tool_output_with_brackets_is_neither_swallowed_nor_fatal():
    """CR-E4: `finding.message` and `stage.output_tail` come straight from
    mypy/ruff/eslint/pytest and were printed through Rich with markup on.
    mypy emits `list[int]` constantly, and it rendered as `list` -- the
    reader lost the part that matters. Worse, an output_tail containing
    `[/dim]` raised MarkupError out of render() AFTER the table had printed,
    so the user got no failure output at all. Same class as A1.67/A1.48/
    A1.91. Escaping fixed these two and not every case, so the lines are
    `Text` now (OPEN-245); the tests below pin the rest.
    """
    buffer = StringIO()
    console = Console(file=buffer, width=120)
    typecheck = StageResult(
        name="typecheck",
        outcome=FAILED,
        blocking=True,
        findings=(Finding("a.py", 3, 'incompatible type "list[int]"; expected "dict[str, Any]"'),),
        detail="1 error",
    )
    test = StageResult(
        name="test",
        outcome=FAILED,
        blocking=True,
        output_tail="assert '[/dim]' in out",
    )

    render(
        VerifyReport(passed=False, stages=(typecheck, test), blocker=typecheck, escalate=False),
        console,
    )

    output = buffer.getvalue()
    assert "list[int]" in output
    assert "dict[str, Any]" in output
    assert "[/dim]" in output


# --- OPEN-245, OPEN-260: tool text prints exactly as the tool wrote it ---
#
# Every console here is built as cli.py:127 builds Rudra's, markup, emoji
# and highlighting on. `rudra verify`'s report is console text no model
# reads (cli.py is render's one caller), so it prints what pytest, mypy and
# ruff wrote. Control characters are the one exception: `printable` shows
# them as visible text (OPEN-233).


def _printed(report: VerifyReport) -> str:
    """What `render` shows, colourless, wide enough that no line wraps."""
    console = Console(file=StringIO(), width=1000, color_system=None)
    render(report, console)
    return console.file.getvalue()


def _failed(stage_result: StageResult) -> VerifyReport:
    return VerifyReport(
        passed=False, stages=(stage_result,), blocker=stage_result, escalate=stage_result.escalate
    )


def _last_line(report: VerifyReport) -> str:
    return [row for row in _printed(report).splitlines() if row.strip()][-1].strip()


# The replay's six report cases
# (scripts/evidence/open244-245-log-and-verify-markup-2026-12-28/replay.py).
_REPLAYED = [
    pytest.param(
        Finding("tests/test_a.py", 100, "AssertionError"),
        "",
        "tests/test_a.py:100: AssertionError",
        id="finding-at-line-100",
    ),
    pytest.param(
        Finding("a.py", 3, "assert '\\[' == 'x'"),
        "",
        "a.py:3: assert '\\[' == 'x'",
        id="finding-\\[",
    ),
    pytest.param(
        Finding("a.py", None, "ends in C:\\Users\\"),
        "",
        "a.py: ends in C:\\Users\\",
        id="finding-trailing-backslash",
    ),
    pytest.param(
        None, "tests/test_a.py:100: in test_x", "tests/test_a.py:100: in test_x", id="tail-frame"
    ),
    pytest.param(None, "grep -E '\\[0-9]+'", "grep -E '\\[0-9]+'", id="tail-regex"),
    pytest.param(None, "ok\x1b[2J", "ok\\x1b[2J", id="tail-ESC"),
]


@pytest.mark.parametrize(("finding", "tail", "shown"), _REPLAYED)
def test_a_finding_and_the_output_tail_print_as_the_tool_wrote_them(finding, tail, shown):
    stage_result = StageResult(
        name="test",
        outcome=FAILED,
        blocking=True,
        findings=(finding,) if finding else (),
        output_tail=tail,
    )
    assert _last_line(_failed(stage_result)) == shown


def test_a_raw_escape_in_the_output_tail_never_reaches_the_terminal():
    stage_result = StageResult(
        name="test", outcome=FAILED, blocking=True, output_tail="\x1b]0;pwned\x07 \x1b[2J"
    )
    out = _printed(_failed(stage_result))
    assert "\x1b" not in out and "\x07" not in out
    assert "\\x1b]0;pwned\\x07 \\x1b[2J" in out


_TOOL_TEXT = "q\\[1] :100: x\\"
"""`\\[`, an emoji code and a trailing backslash: the three things escape()
cannot print back."""


def _missing_tool(detail: str) -> StageResult:
    """MISSING_TOOL's detail IS the tool's stderr (verify/pipeline.py:400)."""
    return stage("typecheck", MISSING_TOOL, escalate=True, detail=detail)


def test_the_detail_cell_prints_as_the_tool_wrote_it():
    rows = [row for row in _printed(_failed(_missing_tool(_TOOL_TEXT))).splitlines()]
    row = next(row for row in rows if row.startswith("│ typecheck"))
    assert row.split("│")[3].strip() == _TOOL_TEXT  # the column pads it


@pytest.mark.parametrize(
    "detail",
    [_TOOL_TEXT, "tool says [/dim] oops", "mypy: error: [bold]x", "grep -E '\\[0-9]+'"],
)
def test_the_verdict_line_prints_a_blockers_detail_as_written(detail):
    """OPEN-260. `[/dim]` raised MarkupError out of render() after the table
    had printed, CR-E4's crash on the one line CR-E4 left as markup."""
    verdict = next(
        row for row in _printed(_failed(_missing_tool(detail))).splitlines() if "✗" in row
    )
    assert verdict == f"✗ failed — typecheck (missing_tool): {detail}"


def test_the_verdict_line_prints_a_passing_stages_detail_as_written():
    report = VerifyReport.from_stages(
        [
            stage("syntax", PASSED),
            stage("lint", PASSED, blocking=False),
            stage("typecheck", NOT_APPLICABLE, detail=_TOOL_TEXT),
            stage("test", PASSED),
            stage("stubs", PASSED),
        ]
    )
    verdict = next(row for row in _printed(report).splitlines() if "✓" in row)
    assert verdict == f"✓ passed — 1 of 5 stages did not run (typecheck: {_TOOL_TEXT})"


def test_random_tool_text_prints_as_written_in_every_field():
    """The property OPEN-236's fuzz.py measured for `rudra audit`, here over
    a finding, the output tail and a blocker's detail."""
    import random

    from rudra.trace.render import printable

    alphabet = ["\\", "[", "]", "/", "@", "#", ":", "=", "a", " ", "100", ":100:", "\x1b"]
    rng = random.Random(245)
    wrong = []
    for _ in range(500):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 12))).strip() or "a"
        cases = [
            (StageResult("test", FAILED, True, findings=(Finding("a.py", 3, s),)), f"a.py:3: {s}"),
            (StageResult("test", FAILED, True, output_tail=s), s),
            (_missing_tool(s), f"✗ failed — typecheck (missing_tool): {s}"),
        ]
        for stage_result, want in cases:
            printed = _printed(_failed(stage_result)).splitlines()
            if printable(want) not in [row.strip() for row in printed]:
                wrong.append((stage_result.name, s))
    assert wrong == [], f"{len(wrong)} misprint, e.g. {wrong[:3]!r}"


# --- The fix changes what text prints, never how a line is coloured ---


def _render_before_open245(report: VerifyReport, console: Console) -> None:
    """`render` as it was before OPEN-245 (413641c): markup strings through
    `escape`. Kept as the oracle for colour, for text that markup never
    touched."""
    from rich.markup import escape
    from rich.table import Table

    from rudra.verify.report import _MAX_RENDERED_FINDINGS, _STYLES
    from rudra.verify.result import STAGE_ORDER

    produced = {s.name: s for s in report.stages}
    stopped_at = report.blocker.name if report.blocker is not None else None
    table = Table(title="rudra verify", header_style="bold")
    for column in ("Stage", "Outcome", "Detail"):
        table.add_column(column, overflow="fold")
    for name in STAGE_ORDER:
        s = produced.get(name)
        if s is None:
            reason = f"not run (stopped at {stopped_at})" if stopped_at else "not run"
            table.add_row(name, "—", f"[dim]{reason}[/dim]")
            continue
        outcome = s.outcome + ("  (advisory)" if not s.blocking else "")
        style = _STYLES.get(s.outcome, "")
        detail = s.detail
        if s.docs_anchor:
            detail = f"{detail} — see {s.docs_anchor}" if detail else f"see {s.docs_anchor}"
        table.add_row(name, f"[{style}]{outcome}[/{style}]" if style else outcome, escape(detail))
    console.print(table)
    marker = "✓" if report.passed else "✗"
    console.print(f"\n{marker} {verdict_line(report)}")
    for s in report.stages:
        if s.outcome != FAILED or not (s.findings or s.output_tail):
            continue
        console.print(f"\n[bold]{s.name}[/bold]")
        for finding in s.findings[:_MAX_RENDERED_FINDINGS]:
            location = f"{finding.file}:{finding.line}" if finding.line else finding.file
            console.print(f"  {escape(location)}: {escape(finding.message)}")
        if not s.findings and s.output_tail:
            console.print(escape(s.output_tail))


def _coloured(draw) -> str:
    console = Console(file=StringIO(), width=200, force_terminal=True, color_system="truecolor")
    draw(console)
    return console.file.getvalue()


_BENIGN_FAILED = VerifyReport(
    passed=False,
    stages=(
        stage("syntax", PASSED, detail="3 file(s) parsed"),
        stage(
            "lint",
            FAILED,
            blocking=False,
            detail="1 problem",
            findings=(
                Finding("src/app.py", 12, "F401 'os' imported but unused"),
                Finding("src/app.py", None, "file is not formatted"),
            ),
        ),
        stage(
            "typecheck",
            MISSING_TOOL,
            escalate=True,
            detail="mypy: command not found",
            docs_anchor="Documentation/10-verification.md#python",
        ),
        stage(
            "test",
            FAILED,
            output_tail="tests/test_app.py:42: in test_add\n    assert add(1, 2) == 4\nE   assert 3 == 4",
        ),
    ),
    blocker=stage(
        "typecheck",
        MISSING_TOOL,
        escalate=True,
        detail="mypy: command not found",
        docs_anchor="Documentation/10-verification.md#python",
    ),
    escalate=True,
)
_BENIGN_PASSED = VerifyReport.from_stages(
    [
        stage("syntax", PASSED, detail="3 file(s) parsed"),
        stage("lint", FAILED, blocking=False, detail="2 problems"),
        stage("typecheck", NOT_APPLICABLE, detail="plain JavaScript project"),
        stage("test", PASSED, detail="12 run"),
        stage("stubs", PASSED, detail="2 changed file(s) scanned"),
    ]
)


@pytest.mark.parametrize("report", [_BENIGN_FAILED, _BENIGN_PASSED], ids=["failed", "passed"])
def test_the_report_is_coloured_as_it_was_before(report):
    """Highlighting included: Console highlights a printed str and not a
    `Text`, so the verdict, the findings and the tail keep their colours
    only if the fix applies the highlighter itself."""
    assert _coloured(lambda c: render(report, c)) == _coloured(
        lambda c: _render_before_open245(report, c)
    )
