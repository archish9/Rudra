"""Rendering only. Nothing here decides anything.

The verdict never says a bare "passed": a gate reporting success while
three stages were skipped is A1.57 at report level, so every stage that
did not produce a result is named.
"""

from __future__ import annotations

from dataclasses import asdict

from rich.console import Console
from rich.table import Table
from rich.text import Text

from rudra.permissions.near_miss import notice_lines
from rudra.trace.render import printable, text_line
from rudra.verify.result import (
    COVERED_BY,
    DENIED,
    FAILED,
    MISSING_TOOL,
    NOT_APPLICABLE,
    PASSED,
    STAGE_ORDER,
    VerifyReport,
)

_EXIT_OK = 0
_EXIT_FAILED = 1
_EXIT_ESCALATE = 2

# Outcomes that mean the stage produced no judgement about the code.
_INCONCLUSIVE = frozenset({NOT_APPLICABLE, COVERED_BY})

_STYLES = {
    PASSED: "green",
    FAILED: "red",
    DENIED: "yellow",
    MISSING_TOOL: "yellow",
    NOT_APPLICABLE: "dim",
    COVERED_BY: "dim",
}

_MAX_RENDERED_FINDINGS = 20


def exit_code(report: VerifyReport) -> int:
    """0 passed, 1 a blocking stage failed, 2 escalation.

    2 already means "the environment is wrong, not your code" in this CLI --
    a non-TTY under mode = "ask" exits 2 before any model call -- so
    escalation maps onto it rather than inventing a code.
    """
    if report.escalate:
        return _EXIT_ESCALATE
    return _EXIT_OK if report.passed else _EXIT_FAILED


def verdict_line(report: VerifyReport) -> str:
    """One line, and it always accounts for all five stages."""
    if not report.passed and report.blocker is not None:
        blocker = report.blocker
        line = f"failed — {blocker.name} ({blocker.outcome})"
        if blocker.detail:
            line = f"{line}: {blocker.detail}"
        if blocker.docs_anchor:
            line = f"{line} — see {blocker.docs_anchor}"
        return line

    inconclusive = [stage for stage in report.stages if stage.outcome in _INCONCLUSIVE]
    accounted = {stage.name for stage in report.stages}
    absent = [name for name in STAGE_ORDER if name not in accounted]

    skipped = len(inconclusive) + len(absent)
    advisory = [stage for stage in report.stages if stage.outcome == FAILED and not stage.blocking]
    if skipped == 0 and not advisory:
        return f"passed — all {len(STAGE_ORDER)} stages ran clean"
    if skipped == 0:
        # _INCONCLUSIVE covers NOT_APPLICABLE and COVERED_BY only, so a
        # non-blocking FAILED stage counted as clean and the verdict said
        # "all 5 stages ran clean" over a lint stage reporting 12 problems.
        # The module's own rule -- a gate reporting success while stages
        # were skipped is A1.57 at report level -- was broken by the
        # sentence itself, and this verdict heads verify.log (CR-E9).
        # The parenthetical is conditional (OPEN-51): typecheck always
        # carries a detail, so an unconditional one read correctly for the
        # case this was written against and headed verify.log as `lint ()`
        # for every other advisory stage. The stage is still NAMED -- that
        # is CR-E9 and it is not what is being trimmed.
        names = ", ".join(
            f"{stage.name} ({stage.detail})" if stage.detail else stage.name for stage in advisory
        )
        return f"passed — {names} failed (advisory)"

    reasons = [f"{stage.name}: {stage.detail or stage.outcome}" for stage in inconclusive]
    reasons.extend(f"{name}: did not run" for name in absent)
    return f"passed — {skipped} of {len(STAGE_ORDER)} stages did not run ({'; '.join(reasons)})"


def to_dict(report: VerifyReport) -> dict:
    """The --json payload. Every field the human table shows, plus findings."""
    return {
        "passed": report.passed,
        "escalate": report.escalate,
        "blocker": report.blocker.name if report.blocker is not None else None,
        "verdict": verdict_line(report),
        "exit_code": exit_code(report),
        "stages": [
            {
                **asdict(stage),
                "command": list(stage.command) if stage.command else None,
                "findings": [asdict(finding) for finding in stage.findings],
            }
            for stage in report.stages
        ],
    }


def render(report: VerifyReport, console: Console) -> None:
    """The human view: one row per stage, then the verdict and the tail.

    Every line that holds a tool's text is a `rich.text.Text`, never markup
    (OPEN-245, OPEN-260). A finding, the output tail and a stage's detail
    come straight from mypy/ruff/eslint/pytest; for MISSING_TOOL the detail
    IS the tool's stderr (pipeline.py:400), and the verdict line carries it.
    As markup, mypy's `list[int]` printed as `list` and a `[/dim]` raised
    MarkupError after the table had printed, so the user saw no failure
    output at all (CR-E4, same class as A1.67 / A1.48 / A1.91). `escape`
    fixed those two and cannot fix the rest: `\\[` lost its backslash, a
    trailing backslash printed doubled, and pytest's `file:100:` printed as
    `file💯`. Text in a `Text` is never parsed. `printable` shows control
    characters as visible text (OPEN-233), and `text_line` highlights a line
    the way Console highlights a printed str, so the colours are unchanged.
    A table cell is never highlighted, so it is a plain `Text`. A str here
    is Rudra's own fixed markup.
    """
    produced = {stage.name: stage for stage in report.stages}
    stopped_at = report.blocker.name if report.blocker is not None else None

    table = Table(title="rudra verify", header_style="bold")
    for column in ("Stage", "Outcome", "Detail"):
        table.add_column(column, overflow="fold")

    for name in STAGE_ORDER:
        stage = produced.get(name)
        if stage is None:
            reason = f"not run (stopped at {stopped_at})" if stopped_at else "not run"
            table.add_row(name, "—", f"[dim]{reason}[/dim]")
            continue
        outcome = stage.outcome + ("  (advisory)" if not stage.blocking else "")
        style = _STYLES.get(stage.outcome, "")
        detail = stage.detail
        if stage.docs_anchor:
            detail = f"{detail} — see {stage.docs_anchor}" if detail else f"see {stage.docs_anchor}"
        outcome_cell = f"[{style}]{outcome}[/{style}]" if style else outcome
        table.add_row(name, outcome_cell, Text(printable(detail)))

    console.print(table)

    marker = "✓" if report.passed else "✗"
    console.print(text_line(f"\n{marker} {printable(verdict_line(report))}"), emoji=False)

    # A denied stage whose command an allow rule missed only as written
    # (OPEN-249). Here and not in `verdict_line`, which heads verify.log and
    # the --json verdict, and never in `detail`, which a run's task note
    # quotes to models. Whole lines (soft_wrap), so the spelling copies.
    for stage in report.stages:
        if stage.near_miss is None:
            continue
        console.print(f"\n[bold]{stage.name}[/bold]")
        for line in notice_lines(stage.near_miss.rule, stage.near_miss.command):
            console.print(Text(f"  {printable(line)}"), emoji=False, soft_wrap=True)

    for stage in report.stages:
        if stage.outcome != FAILED or not (stage.findings or stage.output_tail):
            continue
        console.print(f"\n[bold]{stage.name}[/bold]")
        for finding in stage.findings[:_MAX_RENDERED_FINDINGS]:
            location = f"{finding.file}:{finding.line}" if finding.line else finding.file
            line = text_line(f"  {printable(location)}: {printable(finding.message)}")
            console.print(line, emoji=False)
        if not stage.findings and stage.output_tail:
            console.print(text_line(printable(stage.output_tail)), emoji=False)


__all__ = ["exit_code", "render", "to_dict", "verdict_line"]
