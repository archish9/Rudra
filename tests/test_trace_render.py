"""Rendering is pure, and model text prints as written (Step 15a, C9.1 / A1.67).

Model output and tool results are DATA. Printed through Rich as markup,
`[pending]` is a style tag and vanishes -- which is exactly what A1.67
measured on read_ledger's output: the user saw `t1    write the parser`
with no status, the one thing the tool exists to report.

Every test prints through a console built as `cli.py:127` builds Rudra's,
with markup, emoji and highlighting on, so no test depends on how a caller
prints a line.
"""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from rudra.trace import TraceEvent, TraceKind, TraceLevel
from rudra.trace.render import AI_TEXT_CHARS, render


def _event(kind, **kwargs):
    base = {"role": "coder", "namespace": (), "index": 1}
    return TraceEvent(kind=kind, **{**base, **kwargs})


def _plain(lines) -> str:
    """What a terminal shows for `lines`, without colour, newline-stripped.
    Wide enough that no line here wraps."""
    console = Console(file=io.StringIO(), width=10_000, color_system=None)
    for line in lines:
        console.print(line)
    return console.file.getvalue().rstrip("\n")


def test_a_tool_result_containing_markup_survives_rendering():
    event = _event(TraceKind.TOOL_RESULT, name="read_ledger", payload="t1  [pending]  parse")
    assert "t1  [pending]  parse" in _plain(render(event, level=TraceLevel.NORMAL))


def test_a_tool_call_names_the_tool_and_the_role():
    event = _event(TraceKind.TOOL_CALL, name="write_file", payload="{'file_path': 'a.py'}")
    line = _plain(render(event, level=TraceLevel.NORMAL))
    assert "write_file" in line
    assert "coder" in line


def test_ai_text_is_hidden_at_normal_and_shown_at_verbose():
    event = _event(TraceKind.AI_TEXT, payload="thinking about the parser")
    assert render(event, level=TraceLevel.NORMAL) == []
    assert "thinking about the parser" in _plain(render(event, level=TraceLevel.VERBOSE))


def test_quiet_keeps_errors_and_drops_everything_else():
    error = _event(TraceKind.TOOL_ERROR, name="execute", payload="Error: boom")
    call = _event(TraceKind.TOOL_CALL, name="execute", payload="{}")
    assert render(error, level=TraceLevel.QUIET) != []
    assert render(call, level=TraceLevel.QUIET) == []


def test_long_payloads_truncate_at_normal_and_survive_at_verbose():
    long = "x" * (AI_TEXT_CHARS * 3)
    event = _event(TraceKind.TOOL_RESULT, name="execute", payload=long)
    normal = _plain(render(event, level=TraceLevel.NORMAL))
    verbose = _plain(render(event, level=TraceLevel.VERBOSE))
    assert len(normal) < len(long)
    assert "+" in normal  # the "… +N chars" marker
    assert long in verbose


def test_a_subagent_line_names_its_namespace():
    event = _event(TraceKind.TOOL_CALL, namespace=("task:1",), name="write_file", payload="{}")
    assert "task:1" in _plain(render(event, level=TraceLevel.NORMAL))


def test_a_tool_name_containing_markup_is_escaped_too():
    """The tool name is model-supplied on a hallucinated call, so it is
    data on exactly the same footing as the payload."""
    event = _event(TraceKind.TOOL_CALL, name="[bold]write", payload="{}")
    assert "[bold]write" in _plain(render(event, level=TraceLevel.NORMAL))


def test_a_notice_is_hidden_at_normal_and_shown_at_verbose():
    """OPEN-44's kind decision, and OPEN-45 inherits the level. A notice is
    something RUDRA did, not something the model did; on screen it belongs
    where OTHER already sat. The halt gets its own console line from
    loop/engine.py, and both reach the debug log whatever the level --
    recorders bypass this filter (trace/sink.py, OPEN-7).
    """
    event = _event(TraceKind.NOTICE, name="guard", payload="'write_file' on '/DONE' repeated 3x")
    assert render(event, level=TraceLevel.NORMAL) == []
    assert "repeated 3x" in _plain(render(event, level=TraceLevel.VERBOSE))


def test_a_notice_escapes_its_payload():
    event = _event(TraceKind.NOTICE, name="guard", payload="'read_file' on '[pending]' repeated")
    assert "'[pending]'" in _plain(render(event, level=TraceLevel.VERBOSE))


def test_printable_shows_every_control_character_but_newline_and_tab():
    from rudra.trace.render import printable

    assert printable("a\x1b[2Jb\x00c\x7fd\x9be\tf\ng") == "a\\x1b[2Jb\\x00c\\x7fd\\x9be\tf\ng"


def test_printable_shows_a_lone_surrogate():
    """`json.loads` turns a model's `\\ud83d` into a lone surrogate, which no
    UTF-8 stream can write: printed raw it is a UnicodeEncodeError."""
    from rudra.trace.render import printable

    assert printable("a\ud83db") == "a\\ud83db"


# --- OPEN-233 / OPEN-234 / OPEN-243: model text prints as the model wrote it ---
#
# Rich markup cannot carry arbitrary text: its parser turns every `\[` into `[`
# (rich/markup.py:156), `escape` doubles a trailing backslash, and `:name:`
# becomes an emoji whatever `escape` does. The cases are the rows' own.

_AS_WRITTEN = [
    'git commit -m ":sparkles: add"',  # an emoji code (OPEN-234 1)
    "dir C:\\Users\\",  # a trailing backslash (OPEN-234 2)
    "grep -E '\\[0-9]+'",  # a backslash before a non-tag bracket (OPEN-234 3)
    "[1:100:2]",  # an emoji code inside brackets (OPEN-234 1)
]
_TERMINAL_ESCAPES = "\x1b]0;pwned\x07 \x1b[2J"  # OPEN-233: sets the title, clears the screen

_PREFIX = {
    TraceKind.TOOL_CALL: "[coder] → [1] CALL execute  ",
    TraceKind.TOOL_RESULT: "[coder] ✓ [1] execute: ",
    TraceKind.TOOL_ERROR: "[coder] ✗ [1] ERROR from execute:\n",
    TraceKind.AI_TEXT: "[coder] ← [1] AI  ",
    TraceKind.NOTICE: "[coder] ! [1] execute: ",
    TraceKind.USER: "[coder] [1] USER: ",
    TraceKind.OTHER: "[coder] [1] execute: ",
}
"""What each kind prints before its payload; every kind ends with it."""

_SHOWN = [
    (kind, level)
    for kind in _PREFIX
    for level in (TraceLevel.NORMAL, TraceLevel.VERBOSE)
    if render(_event(kind, name="execute", payload="x"), level=level)
]


@pytest.mark.parametrize("payload", _AS_WRITTEN)
@pytest.mark.parametrize(("kind", "level"), _SHOWN, ids=lambda v: getattr(v, "name", v))
def test_a_payload_prints_exactly_as_the_model_wrote_it(kind, level, payload):
    event = _event(kind, name="execute", payload=payload)
    assert _plain(render(event, level=level)) == _PREFIX[kind] + payload


@pytest.mark.parametrize(("kind", "level"), _SHOWN, ids=lambda v: getattr(v, "name", v))
def test_a_terminal_escape_in_a_payload_prints_as_visible_text(kind, level):
    """No raw ESC reaches the terminal; `printable` shows each control
    character as `\\xNN`, the BEL included, which Rich would have dropped."""
    event = _event(kind, name="execute", payload=_TERMINAL_ESCAPES)
    out = _plain(render(event, level=level))
    assert "\x1b" not in out
    assert out == _PREFIX[kind] + "\\x1b]0;pwned\\x07 \\x1b[2J"


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("\x1b[2Jx", "\\x1b[2Jx"),
        (":sparkles:", ":sparkles:"),
        ("a\\[0-9]", "a\\[0-9]"),
        ("tool\\", "tool\\"),
    ],
)
def test_a_tool_name_prints_exactly_as_the_model_wrote_it(name, shown):
    """OPEN-243. On a hallucinated call the name is the model's own text."""
    event = _event(TraceKind.TOOL_CALL, name=name, payload="{}")
    assert _plain(render(event, level=TraceLevel.NORMAL)) == f"[coder] → [1] CALL {shown}  {{}}"


def test_a_namespace_prints_exactly_as_given():
    """OPEN-243: the tag goes through `printable` like everything else."""
    event = _event(TraceKind.TOOL_CALL, namespace=("tools:\x1b[2J", ":sparkles:"), name="x")
    out = _plain(render(event, level=TraceLevel.NORMAL))
    assert out.startswith("[coder:tools:\\x1b[2J::sparkles:] → [1] CALL x")
    assert "\x1b" not in out


def test_normal_cuts_the_text_the_model_wrote_and_counts_what_it_cut():
    """The cut is made on the raw text, then shown: a control character is
    never split into a half-written `\\x1`, and `+N` counts characters of
    the payload, not of its visible spelling."""
    event = _event(TraceKind.TOOL_CALL, name="execute", payload="\x1b" * 500)
    out = _plain(render(event, level=TraceLevel.NORMAL))
    assert out == _PREFIX[TraceKind.TOOL_CALL] + "\\x1b" * 400 + " … +100 chars"


def test_a_cut_that_ends_in_a_backslash_prints_one_backslash():
    """`escape` doubled it: the marker follows the cut, and a space is no tag."""
    event = _event(TraceKind.TOOL_RESULT, name="execute", payload="x" * 399 + "\\" + "y")
    out = _plain(render(event, level=TraceLevel.NORMAL))
    assert out == _PREFIX[TraceKind.TOOL_RESULT] + "x" * 399 + "\\ … +1 chars"


def test_a_cut_payload_holding_markup_prints_it_and_the_marker():
    event = _event(TraceKind.TOOL_RESULT, name="execute", payload="[bold]" + "x" * 500)
    out = _plain(render(event, level=TraceLevel.NORMAL))
    assert out == _PREFIX[TraceKind.TOOL_RESULT] + "[bold]" + "x" * 394 + " … +106 chars"


def test_verbose_never_cuts_and_keeps_newlines():
    payload = "line one [x]\\\n" + "y" * 1000
    event = _event(TraceKind.TOOL_RESULT, name="execute", payload=payload)
    assert (
        _plain(render(event, level=TraceLevel.VERBOSE)) == _PREFIX[TraceKind.TOOL_RESULT] + payload
    )


def test_model_text_prints_as_written_in_every_field():
    """HOW-IT-FAILS.md's fuzz property (OPEN-236), for the trace: seeded,
    over the characters Rich's parser and emoji replacement act on."""
    import random

    from rudra.trace.render import printable

    alphabet = [
        "\\",
        "\\",
        "[",
        "]",
        "/",
        "@",
        "#",
        ":",
        "=",
        "a",
        "x",
        " ",
        ":sparkles:",
        ":100:",
        "\x1b",
    ]
    rng = random.Random(233)
    wrong = []
    for _ in range(1500):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 12))).strip() or "a"
        shown = printable(s)
        for level in (TraceLevel.NORMAL, TraceLevel.VERBOSE):
            event = _event(TraceKind.TOOL_CALL, namespace=(s,), name=s, payload=s)
            if _plain(render(event, level=level)) != f"[coder:{shown}] → [1] CALL {shown}  {shown}":
                wrong.append((level.name, s))
    assert wrong == [], f"{len(wrong)} misprint, e.g. {wrong[:3]!r}"


# --- The fix changes what text prints, never how a line is coloured ---

_BENIGN = "{'file_path': 'a.py', 'n': 3}"
_MARKUP_BEFORE = {
    TraceKind.TOOL_CALL: f"[bold cyan]\\[coder] → \\[1] CALL[/bold cyan] [yellow]execute[/yellow]  {_BENIGN}",
    TraceKind.TOOL_RESULT: f"[green]\\[coder] ✓ \\[1] execute:[/green] {_BENIGN}",
    TraceKind.TOOL_ERROR: f"[bold red]\\[coder] ✗ \\[1] ERROR from execute:[/bold red]\n[red]{_BENIGN}[/red]",
    TraceKind.AI_TEXT: f"[bold cyan]\\[coder] ← \\[1] AI[/bold cyan]  {_BENIGN}",
    TraceKind.NOTICE: f"[yellow]\\[coder] ! \\[1] execute:[/yellow] {_BENIGN}",
    TraceKind.USER: f"[dim]\\[coder] \\[1] USER: {_BENIGN}[/dim]",
    TraceKind.OTHER: f"[dim]\\[coder] \\[1] execute: {_BENIGN}[/dim]",
}
"""The markup each kind rendered before OPEN-234, for a payload markup never
touched. Printed through a colour console, Rich's highlighter included."""


def _coloured(lines) -> str:
    console = Console(file=io.StringIO(), width=1000, force_terminal=True, color_system="truecolor")
    for line in lines:
        console.print(line)
    return console.file.getvalue()


@pytest.mark.parametrize("kind", list(_MARKUP_BEFORE), ids=lambda k: k.name)
def test_a_line_is_coloured_as_it_was_before(kind):
    event = _event(kind, name="execute", payload=_BENIGN)
    assert _coloured(render(event, level=TraceLevel.VERBOSE)) == _coloured([_MARKUP_BEFORE[kind]])


def test_the_cut_marker_is_coloured_as_it_was_before():
    event = _event(TraceKind.TOOL_RESULT, name="execute", payload="x" * 500)
    before = f"[green]\\[coder] ✓ \\[1] execute:[/green] {'x' * 400} [dim]… +100 chars[/dim]"
    assert _coloured(render(event, level=TraceLevel.NORMAL)) == _coloured([before])
