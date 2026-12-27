"""The permission log, read back and grouped by run (OPEN-215). Pure.

`rudra audit` prints what this module returns. `.rudra/run/logs/
permissions.jsonl` is one file per project, appended across runs and never
pruned (`AuditLog` opens it in "a"; `state/archive.py` copies it out and
leaves it in place), so reading it is linear in its size: every call reads
the whole file. A run is the `run` key `AuditLog` writes since OPEN-215.
Lines without one, from `rudra verify` or from an older Rudra, form their own
group and are never taken for the last run.

Every field a model can write -- `arg`, and `rule`, which can echo a model's
spelling -- goes through `trace.render.printable` and then
`rich.markup.escape`. Escaping alone is not enough: Rich passes ESC through,
so a command holding `\\x1b[2J` would clear the user's terminal (OPEN-233).

Imports nothing from agent/, loop/ or subagents/.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from rich.markup import escape

from rudra.trace.render import printable

DECISIONS: frozenset[str] = frozenset({"allow", "deny", "approve", "reject"})
"""Every `decision` the gate records. A line with any other is not a record."""

_NONE = "—"
_FLOOR_PREFIX = "<floor:"
_ALIGN_ARG_CHARS = 40
"""Blocked rows pad `arg` to the longest one up to this, so the reasons line
up as the spec's sketch shows. A longer arg is never padded to: one heredoc
command would push every reason off the screen."""


@dataclass(frozen=True)
class AuditRecord:
    """One line of `permissions.jsonl`, with every field of the right type."""

    ts: str
    tool: str
    arg: str | None
    rule: str | None
    mode: str
    decision: str
    source: str
    run: str | None


def _text(value: object, default: str | None) -> str | None:
    return value if isinstance(value, str) else default


def _as_record(entry: object) -> AuditRecord | None:
    if not isinstance(entry, dict):
        return None
    tool = entry.get("tool")
    decision = entry.get("decision")
    # isinstance first: an unhashable `decision` would raise inside `in`.
    if not isinstance(tool, str) or not isinstance(decision, str) or decision not in DECISIONS:
        return None
    run = entry.get("run")
    return AuditRecord(
        ts=_text(entry.get("ts"), "") or "",
        tool=tool,
        arg=_text(entry.get("arg"), None),
        rule=_text(entry.get("rule"), None),
        mode=_text(entry.get("mode"), "") or "",
        decision=decision,
        source=_text(entry.get("source"), "") or "",
        run=run if isinstance(run, str) and run else None,
    )


def read_records(path: Path) -> tuple[list[AuditRecord], int]:
    """The decision records in file order, and how many lines were not one.

    A missing file is `([], 0)`; any other `OSError` propagates for the
    caller to report. Bytes that are not UTF-8 cost only their own line.
    Blank lines are not counted.
    """
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return [], 0
    records: list[AuditRecord] = []
    unreadable = 0
    # "\n", not splitlines(): JSONL is newline-delimited, and splitlines()
    # also breaks on characters such as U+2028 that a hand-edited line may
    # hold. read_text already turned "\r\n" and a lone "\r" into "\n"
    # (universal newlines), so a Windows line ending reads cleanly and a raw
    # CR inside a hand-edited line splits it; json.dumps never writes one.
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            record = _as_record(json.loads(line))
        except (ValueError, RecursionError):
            record = None
        if record is None:
            unreadable += 1
        else:
            records.append(record)
    return records, unreadable


def run_ids(records: Sequence[AuditRecord]) -> list[str]:
    """Distinct run ids, in order of first appearance."""
    return list(dict.fromkeys(r.run for r in records if r.run is not None))


def last_run_id(records: Sequence[AuditRecord]) -> str | None:
    """The run of the last record that has one. A run-less line never is."""
    for record in reversed(records):
        if record.run is not None:
            return record.run
    return None


def _one_line(text: str) -> str:
    return printable(text.replace("\n", " ").replace("\t", " "))


def _markup_safe(text: str, *, tag_follows: bool = False) -> str:
    """`escape(text)`, except where no tag follows.

    Rich's `escape` appends a backslash to text that ends in one, so the
    backslash cannot escape the tag after it. Where nothing follows, or a
    space does, both backslashes print and `dir C:\\Users\\` reads back
    with one too many. Only a field that ends a `[dim]...[/dim]` label needs
    the extra one.
    """
    return escape(text) if tag_follows else escape(text + " ")[:-1]


def _field(text: str | None, *, tag_follows: bool = False) -> str:
    """Model-written text as one line of markup-safe, visible characters."""
    return _NONE if text is None else _markup_safe(_one_line(text), tag_follows=tag_follows)


def _floor_name(rule: str | None, *, tag_follows: bool = False) -> str:
    if rule is not None and rule.startswith(_FLOOR_PREFIX) and rule.endswith(">"):
        rule = rule[len(_FLOOR_PREFIX) : -1]
    return _field(rule, tag_follows=tag_follows)


def blocked_reason(record: AuditRecord) -> str:
    """Why the gate blocked this call, as markup-safe text a tag may follow.

    One label per `source` the engine denies with (`PermissionEngine.decide`,
    `permissions/rules.py`). A source this table does not know prints its raw
    fields rather than a guess.
    """
    source = record.source
    if source == "deny":
        return f"blocked by your rule: deny {_field(record.rule, tag_follows=True)}"
    if source == "floor":
        return f"blocked by built-in rule: {_floor_name(record.rule, tag_follows=True)}"
    if source == "floor-disabled":
        name = _floor_name(record.rule)
        return f"blocked by the mode default (built-in rule {name} is switched off)"
    if source == "fail-closed":
        return "blocked: the file path was missing or could not be resolved"
    if source == "auto-shell":
        return "blocked: --auto runs no commands without --allow-shell"
    if source == "auto-mcp":
        return "blocked: --auto calls no MCP tools without --allow-mcp"
    if source == "mode-default":
        if record.mode == "plan":
            return "blocked: plan mode changes nothing"
        # The A1.53 path: an `ask` for a tool with no interrupt_on entry is
        # denied (permissions/middleware.py).
        return "blocked: this tool has no approval prompt"
    return f"blocked (source {_field(source)}, rule {_field(record.rule)})"


def _local(ts: str) -> datetime | None:
    try:
        return datetime.fromisoformat(ts).astimezone()
    except (ValueError, OverflowError, OSError):
        return None


def _hhmm(ts: str) -> str:
    moment = _local(ts)
    return moment.strftime("%H:%M") if moment is not None else "--:--"


def _decisions(n: int) -> str:
    return f"{n} decision" if n == 1 else f"{n} decisions"


def _arg_cell(arg: str | None) -> str:
    return _NONE if arg is None else _one_line(arg)


def _listed(records: Sequence[AuditRecord], *, reason: bool) -> list[str]:
    width = max(len(_one_line(r.tool)) for r in records)
    arg_width = max(
        (n for n in (len(_arg_cell(r.arg)) for r in records) if n <= _ALIGN_ARG_CHARS),
        default=0,
    )
    lines = []
    for r in records:
        tool = _markup_safe(_one_line(r.tool).ljust(width))
        if reason:
            arg = _markup_safe(_arg_cell(r.arg).ljust(arg_width))
            line = f"  {_hhmm(r.ts)}  {tool}  {arg}  [dim]{blocked_reason(r)}[/dim]"
        else:
            line = f"  {_hhmm(r.ts)}  {tool}  {_field(r.arg)}"
        lines.append(line)
    return lines


def _counted(records: Sequence[AuditRecord]) -> str:
    counts = Counter(r.tool for r in records)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return " · ".join(f"{_field(tool)} {n}" for tool, n in ordered)


def render_run(
    run_id: str | None, records: Sequence[AuditRecord], *, last: bool = False
) -> list[str]:
    """Rich-markup lines for one run's records, or for the run-less group.

    Print them with `emoji=False`: `escape` leaves `:name:` codes alone, so
    with emoji on `:sparkles:` in a command would print as an emoji.
    """
    if run_id is None:
        lines = [
            f"[bold]Not tied to a run[/bold] · {_decisions(len(records))}",
            "[dim]rudra verify, or written before Rudra recorded run ids[/dim]",
        ]
    else:
        first = _local(records[0].ts) if records else None
        when = first.strftime("%Y-%m-%d %H:%M") if first is not None else "time unknown"
        modes = ", ".join(dict.fromkeys(_field(r.mode) for r in records))
        title = "Last run" if last else "Run"
        lines = [
            f"[bold]{title}[/bold] {_field(run_id)} · {when} · mode {modes} · "
            f"{_decisions(len(records))}"
        ]
    lines.append("")

    blocked = [r for r in records if r.decision == "deny"]
    rejected = [r for r in records if r.decision == "reject"]
    approved = [r for r in records if r.decision == "approve"]
    allowed = [r for r in records if r.decision == "allow"]
    if blocked:
        lines.append(f"[red]Blocked ({len(blocked)})[/red]")
        lines.extend(_listed(blocked, reason=True))
    if rejected:
        lines.append(f"[yellow]You rejected ({len(rejected)})[/yellow]")
        lines.extend(_listed(rejected, reason=False))
    if approved:
        lines.append(f"You approved ({len(approved)})   {_counted(approved)}")
    if allowed:
        lines.append(f"Allowed ({len(allowed)})   {_counted(allowed)}")
    return lines


__all__ = [
    "DECISIONS",
    "AuditRecord",
    "blocked_reason",
    "last_run_id",
    "read_records",
    "render_run",
    "run_ids",
]
