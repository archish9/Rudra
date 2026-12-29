# OPEN-236: `rudra audit` passes recorded text through Rich markup, and markup loses text

Written 2026-12-27, after the OPEN-215 fix pass (`91a7d3a`). `rudra audit`
merged into `main` in `07489d6` with this bug known, which left `src/`
unchanged. Line numbers were read at `91a7d3a` and in the installed
Rich 14.3.3 (`.venv/lib/python3.12/site-packages/rich/markup.py`). Re-check
them before editing.

**Background.** `rudra audit` (OPEN-215) reads `.rudra/run/logs/permissions.jsonl`,
one JSON line per permission decision, and prints the last run's blocked and
rejected calls in full, plus counts of allowed calls. Its contract is the
spec `docs/superpowers/specs/2026-12-23-rudra-audit-command-design.md` and
the plan `docs/superpowers/plans/2026-12-27-open-215-rudra-audit.md`. Both
are local and gitignored (`docs/*`), present on the owner's machine only.
The command is `cli.py::audit_command` (`:1113` onward). The report is the
pure `permissions/audit_report.py`. Its tests are
`tests/test_permissions_audit_report.py` and `tests/test_cli_audit.py`.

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
surrogates. `blocked_reason` can then return plain text. Checked 2026-12-27: a `Text`
line holding each of `grep -E '\[0-9]+'`, `:sparkles:`, a rule ending in
`\\\`, `[red]x[/red] [/dim]` and `dir C:\Users\` prints exactly as recorded
through `console.print`, with emoji on or off.

What a fix touches:
- `render_run`, `_listed`, `_counted`, `blocked_reason`, `_field`, and
  `_markup_safe` (which goes away).
- In `cli.py::audit_command`: `say` is typed `str` (`:1135`), and
  `print_lines` takes `list[str]` (`:1153`).
- The tests print lines through `_plain` (`tests/test_permissions_audit_report.py:59`),
  which accepts either kind. `CASES` (`:108`) compares `blocked_reason`'s
  text, whose values do not change. Add `fuzz.py`'s property, seeded and
smaller, as a test, plus the `grep -E '\[0-9]+'` case. Pass the "Recent
runs" ids through `printable` too.

OPEN-234 is the same family in the trace renderer (`trace/render.py::_clip`,
`:81`, also `escape`-based). `grep -E '\[0-9]+'` loses its backslash there
too. The same `Text` approach may suit it, but it has a markup-returning
interface with more callers, so it stays a separate row.

**2026-12-28:** OPEN-234 (and OPEN-233, OPEN-243) was fixed this way on
branch `open-233-234-trace-text-lines`. `trace/render.py::render` returns
`Text` lines, and the tool name and namespace go through `printable` too.
`rudra log`'s own lines and `rudra verify`'s report still print as markup:
OPEN-244 and OPEN-245, explained in
`scripts/evidence/open244-245-log-and-verify-markup-2026-12-28/HOW-IT-FAILS.md`.

**2026-12-29:** OPEN-244 and OPEN-245 were fixed this way on branch
`open-244-245-log-verify-text` (that note's "Fixed" section). The rest of
the console is OPEN-261.

## Replay

    PATH="$PWD/.venv/bin:$PATH" .venv/bin/python \
        scripts/evidence/open236-audit-markup-loses-text-2026-12-27/fuzz.py
    O=$(mktemp -d)   # a NEW directory: AuditLog appends, so a reused one doubles the lines
    .venv/bin/python scripts/evidence/open236-audit-markup-loses-text-2026-12-27/make-logs.py "$O"
    .venv/bin/rudra audit -d "$O/bracket"
    .venv/bin/rudra audit -d "$O/rule-backslashes"
    .venv/bin/rudra audit -d "$O/surrogate-run" --run nope

Run `rudra audit` without piping it into `head`: a closed pipe makes it exit
1, which reads like a failure but isn't one.

## Fixed (2026-12-28, branch `open-236-audit-text-lines`)

The direction above was taken. `render_run` returns `rich.text.Text`
lines; `_markup_safe` is gone; `blocked_reason` returns plain text, styled
`dim` by `_listed`. `cli.py::audit_command` builds every line that holds a
path, an id or a recorded field as `Text`, through `printable`. The replay
found two more cases in the command and they are fixed too: a typed
`--run $'r\xff'` crashed the same way (argv is decoded with
surrogateescape), and the log path lost a backslash before `[`
(`rudra audit -d 'q\[1]'`; on Windows any directory named `[1]`).

After the fix, on this machine: `fuzz.py` prints `0 of 20000 strings print
differently from what was recorded`. `make-logs.py`'s three projects print
`grep -E '\[0-9]+' app.log`, `sed 's/\[@x//' f`, `deny execute:dir*\\`,
`deny execute:dir*\\\` and `Recent runs: r\ud83d` (exit 1, no traceback).
Tests: `tests/test_permissions_audit_report.py` (the cases above and the
fuzz property, 1,500 strings, seed 236, printed with markup and emoji on)
and `tests/test_cli_audit.py` (both surrogate cases, the path, the OSError
text).
