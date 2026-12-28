# OPEN-244 and OPEN-245: `rudra log` and `rudra verify` still print text as Rich markup

Written 2026-12-28 on branch `open-233-234-trace-text-lines`, while fixing
OPEN-233 and OPEN-234 in the trace renderer. Both rows are pre-existing and
were left open, so this note is the hand-off. Line numbers were read on that
branch, whose changes to these two files are comments only, and in the
installed Rich 14.3.3. Check them again before you edit.

The mechanism is the one OPEN-236 found in `rudra audit`, explained in
`scripts/evidence/open236-audit-markup-loses-text-2026-12-27/HOW-IT-FAILS.md`.
This note covers only what is specific to these two commands.

## How it must work

A command prints a run id, a path or a tool's output exactly as it is. The
one exception is control characters, which `trace/render.py::printable`
shows as visible text on purpose. It never crashes on text it was given.
`rudra audit` (OPEN-236) and now the trace (OPEN-233, OPEN-234, OPEN-243)
work this way: their lines are `rich.text.Text`, so recorded text is never
parsed as markup or as emoji.

## How it works today

Both commands print through `cli.py:127`'s `console = Console()`. That
console has markup, emoji and highlighting on. Each line is an f-string of
markup with the text passed through `rich.markup.escape`:

- `rudra log` (`cli.py::log_command`):
  - `:1072`, `No transcripts in {escape(str(directory))}`
  - `:1083`, `No transcript for run {escape(run)}`. `run` is the typed `--run`.
  - `:1084`, `Known runs: {', '.join(path.stem ...)}`, inside `[dim]`, not
    escaped at all
  - `:1098`, a table cell `escape(path.stem)`
  - `:1107`, the heading `Run {escape(chosen.stem)}`

  The replayed events themselves print correctly: they go through
  `trace/render.py::render`, which returns `Text` lines on this branch.
- `rudra verify` (`verify/report.py::render`, called at `cli.py:1260`):
  - `:140`, a table cell `escape(detail)`
  - `:161`, a finding, `f"  {escape(location)}: {escape(finding.message)}"`,
    where `location` is `file:line`
  - `:163`, the stage's output, `escape(stage.output_tail)`

## How it fails

1. **`:NNN:` becomes an emoji** (OPEN-245, the common one). Rich replaces a
   `:name:` code while it parses markup, and `escape` does nothing about it.
   pytest and mypy both write `file:line:`, and `:100:` is the emoji 💯, so
   a failure at line 100 prints as `tests/test_a.py💯 AssertionError`. That
   holds for a finding (`:161` builds `file:100` and then appends `: `) and
   for pytest's own frame lines in the output tail (`:163`). Only a number
   that is an emoji name is hit: in Rich 14.3.3 that is `100` and `1234`
   (`rich/_emoji_codes.py`). Line 100 of a test file is common.
2. **A backslash before `[` disappears.** Rich's parser turns every `\[` in
   plain text into `[` (`rich/markup.py:156`). `escape` protects only text
   shaped like a tag. So `grep -E '\[0-9]+'` in a test's output prints as a
   different regex, and `rudra log -d 'q\[1]'` names the wrong directory.
3. **A trailing backslash prints doubled.** `escape` appends a backslash to
   text that ends in one, because it assumes a tag follows. At the end of a
   line nothing follows, so `C:\Users\` prints as `C:\Users\\`.
4. **Markup in a name is applied.** `:1084` does not escape at all, so a
   transcript named `[bold]b.jsonl` is listed as `b`.
5. **A raw ESC reaches the terminal** (OPEN-245, `:163`). `escape` leaves
   control characters alone. Rich strips only BEL, BS, VT, FF and CR, so a
   test that prints `\x1b[2J` clears the screen. This is OPEN-233's fault, in
   output the user's own tests wrote.
6. **A typed `--run` with a byte that is not UTF-8 crashes** (OPEN-244,
   `:1083`). Python decodes argv with surrogateescape, so the byte arrives
   as a lone surrogate. No UTF-8 stream can write one, so `console.print`
   raises `UnicodeEncodeError` and the user sees a traceback (exit 1).
   `rudra audit` had the same crash (OPEN-236).

Who reaches these: rows 1, 2, 3 and 5 of `rudra verify` happen on ordinary
test output. `rudra log`'s rows need a typed id, a hand-named file, or a
project path holding `\[`. Rudra writes hex run ids.

## What has been tried

Nothing on these two commands. Fixing markup with more escaping does not
work: OPEN-236 and OPEN-234 both found that `escape` cannot be made an exact
inverse of Rich's parser, and it never touches emoji codes. Both fixes built
`rich.text.Text` lines instead, with the text passed through `printable`
and nothing else.

## A direction, not a decision

Do what `permissions/audit_report.py` and `trace/render.py` do now. Build each
line as `Text` with `Text.assemble` or `Text.append(text, style=...)`, and
pass every run id, path and tool output through `printable`. For
`rudra verify`, keep `tests/test_verify_report.py::test_tool_output_with_brackets_is_neither_swallowed_nor_fatal`
(CR-E4) green. A `Text` line is never parsed, so it cannot raise the
MarkupError that test guards against. A table cell can be a `Text`: checked
2026-12-28, a `Text` cell holding `q\[1] :100: x\` prints exactly.

## Replay

    PATH="$PWD/.venv/bin:$PATH" .venv/bin/python \
        scripts/evidence/open244-245-log-and-verify-markup-2026-12-28/replay.py

Each case prints the text it gave, what came out, and SAME or DIFFERS. On
2026-12-28 all eight print cases DIFFER and the crash case raises
(`output.txt`). After a fix, all eight should print SAME. The ESC case
expects the visible `\x1b`. The crash case should print the id, made
visible, and exit 1 with no traceback.
