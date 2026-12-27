# OPEN-236: `rudra audit` passes recorded text through Rich markup, and markup loses text

Written 2026-12-27, after the OPEN-215 fix pass (`91a7d3a`, branch
`open-215-rudra-audit`). Line numbers were read there and in the installed
Rich 14.3.3. Re-check them before editing.

## How it must work

`rudra audit` shows what the permission gate recorded. A command, path or
rule must print exactly as it was recorded, except for control characters,
which `trace/render.py::printable` makes visible on purpose. It must never
crash on a line the gate wrote (spec: "never a crash").

## How it works today

`permissions/audit_report.py` builds each output line as a **Rich markup
string**, `[red]…[/red]` and `[dim]…[/dim]` around recorded text, and
`cli.py::audit_command` prints them with `console.print(line, emoji=False)`
(`cli.py:1138`). The recorded text is made "markup-safe" by
`_markup_safe` (`audit_report.py:131-140`), which is Rich's
`escape(text)`, without its extra trailing backslash unless a tag follows
(`tag_follows=True` only for the rule that ends a `[dim]` label, `:163`,
`:165`). The fix pass added that variant to stop `dir C:\Users\` printing
as `C:\Users\\`.

## How it fails

`escape()` is not an exact inverse of Rich's markup parser:

1. **A backslash before a `[` that starts no tag disappears.** `escape`
   only touches text shaped like a tag, `[` followed by `a-z # / @` and a
   closing `]` (`rich/markup.py:12`, `:48-69`). The parser, though, turns
   **every** `\[` in plain text into `[` (`rich/markup.py:156`, "Handle open
   brace escapes"). So `grep -E '\[0-9]+'` prints as `grep -E '[0-9]+'`, a
   different regex. Regexes and `sed` scripts in commands make this common.
   It affects every field and has been there since Task 2 (`6b2a9db`).
2. **Two or more trailing backslashes before `[/dim]` are mangled.**
   `escape` adds a backslash only when the text ends in exactly one
   (`rich/markup.py:67`). A rule ending in `\\` prints with one backslash; a
   rule ending in `\\\` prints `\` and then a literal `[/dim]`.
3. **A lone surrogate in a run id crashes `--run <unknown>`.** The "Recent
   runs" line (`cli.py:1175`) applies `escape` but not `printable`, so
   `UnicodeEncodeError` escapes from `console.print`. Only a tampered log
   holds such a run id (Rudra writes hex ids). Bare `rudra audit` on the
   same log is fine: the heading goes through `printable`.

Measured with `fuzz.py`: 1,675 of 20,000 random strings over
`\ [ ] / @ # : =` print differently from what was recorded (1,191 cause 1,
484 cause 2). Before the fix pass (`efaf1e1`) it was 4,416; the fix pass made
none worse. `make-logs.py` writes one small project per failure;
`output.txt` has what `rudra audit` printed for each.

## What has been tried

Fixing it inside markup: the fix pass's `_markup_safe` handles the single
trailing backslash and nothing else. Every further patch would be another
special case against Rich's parser.

## A direction, not a decision

Stop parsing recorded text as markup at all. Have `render_run` return
`rich.text.Text` lines, built with `Text.append(text, style=...)` or
`Text.assemble(...)`. Recorded text is then never parsed: no `escape`, no
backslash rules, and no emoji either, because emoji codes are replaced only
during markup parsing. `printable` stays, for control characters and
surrogates. `blocked_reason` can then return plain text. The tests compare
plain output, so most keep passing. Add `fuzz.py`'s property, seeded and
smaller, as a test, plus the `grep -E '\[0-9]+'` case. Pass the "Recent
runs" ids through `printable` too.

OPEN-234 is the same family in the trace renderer (`trace/render.py::_clip`,
`:81`, also `escape`-based). `grep -E '\[0-9]+'` loses its backslash there
too. The same `Text` approach may suit it, but it has a markup-returning
interface with more callers, so it stays a separate row.

## Replay

    PATH="$PWD/.venv/bin:$PATH" .venv/bin/python \
        scripts/evidence/open236-audit-markup-loses-text-2026-12-27/fuzz.py
    .venv/bin/python scripts/evidence/open236-audit-markup-loses-text-2026-12-27/make-logs.py /tmp/o236
    .venv/bin/rudra audit -d /tmp/o236/bracket
    .venv/bin/rudra audit -d /tmp/o236/rule-backslashes
    .venv/bin/rudra audit -d /tmp/o236/surrogate-run --run nope

Run `rudra audit` without piping it into `head`: a closed pipe makes it exit
1, which reads like a failure but isn't one.
