"""A TraceEvent, as lines. Pure, and model text is never parsed as markup.

Replaces two hand-written renderers that had already drifted apart:
`planner_agent._log_message`, which printed only the planner, and
`main_agent._log_single_message`, which printed nothing at all -- it had
no callers left after Step 9c deleted the loop that called it. Neither
escaped, which is A1.67 (a task's `[pending]` status swallowed by Rich)
and A1.48 (a config error's `[skills]` swallowed the same way).

The lines are `rich.text.Text`, not markup strings (OPEN-234). Escaping
was not enough and cannot be made enough: Rich's parser turns every `\\[`
in plain text into `[` (rich/markup.py:156) while `escape` protects only
text shaped like a tag, `escape` doubles a trailing backslash that no tag
follows, and a `:name:` code becomes an emoji whatever `escape` does. So
`grep -E '\\[0-9]+'` printed as a different regex and `dir C:\\Users\\` as
`C:\\Users\\\\`. Text in a `Text` is never parsed. Every field the model can
write -- payload, tool name, namespace -- goes through `printable` and
nothing else (OPEN-233, OPEN-243), the way `rudra audit` prints the
permission log (OPEN-236, permissions/audit_report.py).

Truncation lives here as named constants rather than as literals at each
site, because "how much of a tool result is worth a screen" is one
decision and it had already been made twice, differently ([:300] and
[:400] in the two originals).
"""

from __future__ import annotations

import unicodedata

from rich.highlighter import ReprHighlighter
from rich.text import Text

from rudra.trace.events import TraceEvent, TraceKind, TraceLevel

CALL_ARGS_CHARS = 400
"""Tool-call arguments and tool results shown at NORMAL. Carried from the
deleted planner renderer's `[:400]`."""

AI_TEXT_CHARS = 300
"""Assistant prose, shown at VERBOSE. Carried from its `[:300]`."""

OTHER_CHARS = 200
"""Everything else. Carried from its `[:200]`."""

_MIN_LEVEL = {
    TraceKind.TOOL_ERROR: TraceLevel.QUIET,
    TraceKind.TOOL_CALL: TraceLevel.NORMAL,
    TraceKind.TOOL_RESULT: TraceLevel.NORMAL,
    TraceKind.AI_TEXT: TraceLevel.VERBOSE,
    TraceKind.USER: TraceLevel.VERBOSE,
    TraceKind.NOTICE: TraceLevel.VERBOSE,
    TraceKind.OTHER: TraceLevel.VERBOSE,
}
"""VERBOSE for NOTICE, deliberately, and OPEN-45 inherits the choice.

A notice annotates a run rather than reporting on it: one line per
retried model call would bury the trace it is annotating. What must be
seen is printed by the code that decided to act -- loop/engine.py prints
a subagent halt where it happens, the way review_once already prints the
reviewer's (OPEN-35) -- and the debug log holds every notice at every
level, because recorders bypass this filter entirely (trace/sink.py,
OPEN-7)."""


def _visible(ch: str) -> str:
    if ch in "\n\t":
        return ch
    category = unicodedata.category(ch)
    if category == "Cc":
        return f"\\x{ord(ch):02x}"
    if category == "Cs":
        return f"\\u{ord(ch):04x}"
    return ch


def printable(text: str) -> str:
    """`text` with every character a terminal must not be handed made visible.

    `rich.markup.escape` neutralises markup and nothing else, and Rich strips
    only BEL, BS, VT, FF and CR on output, so a raw ESC in model-written text
    reaches the terminal as a live escape sequence (`\\x1b[2J` clears the
    screen; OPEN-233). Each character in Unicode category `Cc` other than
    `\\n` and `\\t` becomes `\\xNN`, two lowercase hex digits (every `Cc`
    is below U+0100). A lone surrogate (`Cs`), which `json.loads` makes of a
    model's `\\ud83d` and which no UTF-8 stream can write, becomes `\\uNNNN`.
    Nothing else changes, markup included: put the result in a
    `rich.text.Text`, never in a markup string (OPEN-234).
    """
    return "".join(_visible(ch) for ch in text)


def _clip(text: str, limit: int, level: TraceLevel) -> Text:
    """Model text, printable, truncated with an honest marker. Never markup.

    VERBOSE never truncates and never flattens newlines: the level exists
    so somebody debugging can see the whole thing, and a "verbose" mode
    that still hides the tail would send them to the debug log for what
    they just asked for.

    The cut is made on the raw text and only then shown, so a control
    character is never split into a half-written `\\x1`, and `+N` counts
    characters of what the model wrote.
    """
    if level >= TraceLevel.VERBOSE:
        return Text(printable(text))
    flat = text.replace("\n", " ")
    if len(flat) <= limit:
        return Text(printable(flat))
    return Text.assemble(printable(flat[:limit]), " ", (f"… +{len(flat) - limit} chars", "dim"))


def _tag(event: TraceEvent) -> str:
    """`[coder]`, or `[coder:task:1]` inside a subgraph.

    Printable and never markup, like every other field: the namespace comes
    from langgraph and the role from a spec, but a bracketed prefix printed
    as markup is the exact shape of the bug this module exists to end.
    """
    who = event.role
    if event.namespace:
        who = f"{who}:{':'.join(event.namespace)}"
    return printable(f"[{who}]")


_HIGHLIGHT = ReprHighlighter()
"""The highlighter `rich.console.Console` applies to a printed str and not
to a `Text`. Applied here, so a line is coloured exactly as it was when it
was markup (`tests/test_trace_render.py` pins it). A highlighter only adds
styles; it never changes a character."""


def text_line(*parts: str | Text | tuple[str, str], style: str = "") -> Text:
    """One line from `parts`, styled and highlighted as `Console.render_str`
    styles a markup line: highlighting first, the line's own styles over it.

    The one way a line that used to be a printed markup str is built as
    `Text` and keeps its colours: the trace here, and `rudra log`'s and
    `rudra verify`'s own lines (OPEN-244, OPEN-245). Pass each part through
    `printable` first; nothing here parses it."""
    line = Text.assemble(*parts)
    if style:
        line.stylize(style)
    shown = _HIGHLIGHT(line.plain)
    shown.copy_styles(line)
    return shown


def render(event: TraceEvent, *, level: TraceLevel) -> list[Text]:
    """`Text` lines for one event, or [] when the level filters it out.

    Print each with `console.print`; nothing in a line is parsed as markup
    or as an emoji code, whatever the console's settings.
    """
    if level < _MIN_LEVEL[event.kind]:
        return []

    tag = _tag(event)
    index = event.index
    name = printable(event.name or "?")

    if event.kind is TraceKind.TOOL_CALL:
        args = _clip(event.payload, CALL_ARGS_CHARS, level)
        return [
            text_line((f"{tag} → [{index}] CALL", "bold cyan"), " ", (name, "yellow"), "  ", args)
        ]

    if event.kind is TraceKind.TOOL_RESULT:
        body = _clip(event.payload, CALL_ARGS_CHARS, level)
        return [text_line((f"{tag} ✓ [{index}] {name}:", "green"), " ", body)]

    if event.kind is TraceKind.TOOL_ERROR:
        body = _clip(event.payload, CALL_ARGS_CHARS, level)
        body.stylize("red")
        return [text_line((f"{tag} ✗ [{index}] ERROR from {name}:", "bold red"), "\n", body)]

    if event.kind is TraceKind.AI_TEXT:
        body = _clip(event.payload, AI_TEXT_CHARS, level)
        return [text_line((f"{tag} ← [{index}] AI", "bold cyan"), "  ", body)]

    if event.kind is TraceKind.NOTICE:
        body = _clip(event.payload, OTHER_CHARS, level)
        return [text_line((f"{tag} ! [{index}] {name}:", "yellow"), " ", body)]

    if event.kind is TraceKind.USER:
        body = _clip(event.payload, OTHER_CHARS, level)
        return [text_line(f"{tag} [{index}] USER: ", body, style="dim")]

    body = _clip(event.payload, OTHER_CHARS, level)
    return [text_line(f"{tag} [{index}] {name}: ", body, style="dim")]


__all__ = ["AI_TEXT_CHARS", "CALL_ARGS_CHARS", "OTHER_CHARS", "printable", "render", "text_line"]
