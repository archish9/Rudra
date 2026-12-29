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

## Fixed (2026-12-29, branch `open-244-245-log-verify-text`)

The direction above was taken. `cli.py::log_command` prints every line that
holds a path or a run id as `Text`, through `printable`, with a `say()`
copied from `rudra audit`'s. `verify/report.py::render` builds the detail
cell, the verdict line, each finding and the output tail the same way, and
no longer imports `escape`. A str in either is Rudra's own fixed markup.

The replay found nothing new, but reading `render` did: the verdict line
(`verify/report.py:145`) printed `verdict_line(report)` as markup with no
escape at all, and that line carries a stage's `detail`, which for a
missing tool is its stderr. A `[/dim]` there raised `MarkupError` after
the table had printed. It was filed as OPEN-260 and fixed here too.

One measurement changed the fix. In Rich 14.3.3, `Console.print` runs its
highlighter over a str and never over a `Text` (a str table cell is not
highlighted either). So a plain `Text` line loses the colours a printed str
had on its numbers, paths and quoted strings. Built that way first, the new
colour tests failed: two for `rudra verify`, three for `rudra log`. The
third failed only once its run ids were all digits, which the highlighter
colours; with hex ids it passed either way, so it now uses digits. The
lines are built with `trace/render.py::text_line`, which was the trace's
private `_line` and is now public. It applies the same highlighter the way
`Console.render_str` does, so a line that holds no markup prints with
exactly the colours it had. The trace module changed only by that rename
and its docstring. A table cell stays a plain `Text`, since it was never
highlighted.

Also measured on 2026-12-29 before relying on it: a `Text` holding
`q\[1] :100: x\ [bold]b :sparkles:` prints exactly through
`console.print`, with emoji on or off, and as a table cell.

After the fix, on this machine, the replay printed:

    OPEN-244: rudra log's own lines
      directory  '/private/var/folders/xc/88jzz3095k39cs1jnr614n2h0000gn/T/tmp4scdjpp0/q\\[1]' -> 'No transcripts in /private/var/folders/xc/88jzz3095k39cs1jnr614n2h0000gn/T/tmp4scdjpp0/q\\[1]/.rudra/run/transcripts' SAME
      known runs '[bold]b' -> 'Known runs: [bold]b' SAME
      --run b'r\xff' -> exit 1, ''
    OPEN-245: rudra verify's report (verify/report.py:161, :163)
      finding at line 100  'tests/test_a.py:100: AssertionError' -> 'tests/test_a.py:100: AssertionError' SAME
      finding, \[          "a.py:3: assert '\\[' == 'x'" -> "a.py:3: assert '\\[' == 'x'" SAME
      finding, trailing \  'a.py: ends in C:\\Users\\' -> 'a.py: ends in C:\\Users\\' SAME
      tail, pytest frame   'tests/test_a.py:100: in test_x' -> 'tests/test_a.py:100: in test_x' SAME
      tail, regex          "grep -E '\\[0-9]+'" -> "grep -E '\\[0-9]+'" SAME
      tail, ESC            'ok\\x1b[2J' -> 'ok\\x1b[2J' SAME

All eight print cases are SAME. The crash case's stderr is now empty: run
directly, `rudra log -d <project> --run $'r\xff'` prints
`No transcript for run r\udcff` and `Known runs: aaa` on stdout, writes
nothing to stderr, and exits 1. OPEN-260's four details (`mypy: error:
[bold]x`, `tool says [/dim] oops`, `file a.py:100: no`,
`grep -E '\[0-9]+'`) each print on the verdict line exactly as given.

Tests:
- `tests/test_cli_log.py`: the directory, "Known runs", a typed `--run`
  (not UTF-8, an ESC, markup), the run table, the replay heading, and an ESC
  in a transcript name. The table, heading and ESC-name tests skip where
  the file system cannot name such a file: Windows reads `\` as a separator
  and refuses `:`. Four tests pin each line's colours against the old markup.
- `tests/test_verify_report.py`: the replay's six report cases, a raw ESC in
  the tail, the detail cell, the verdict line (OPEN-260) for a blocker and
  for a passing stage, and a seeded property (500 strings, seed 245) over a
  finding, the tail and a blocker's detail. Two tests pin the whole report's
  colours against `render` as it was on 413641c. CR-E4's
  `test_tool_output_with_brackets_is_neither_swallowed_nor_fatal` still
  passes.

What is left: about 88 other code lines across Rudra still print model or
tool text through `escape`. They include the approval preview and the plan
a user approves. That is OPEN-261, written up in
`docs/superpowers/specs/2026-12-29-open-261-escape-markup-elsewhere/`.
