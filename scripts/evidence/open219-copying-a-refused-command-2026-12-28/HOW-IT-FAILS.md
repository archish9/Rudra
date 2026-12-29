# Copying a refused command into an `allow` rule (OPEN-219, OPEN-246, OPEN-247, OPEN-248)

Written 2026-12-28 on branch `open-219-allow-rule-quoted-path`, cut from `main`
at `28d8098`. OPEN-219, OPEN-247 and OPEN-248 are fixed on that branch, in
the docs and in `tests/test_docs_permission_examples.py`. OPEN-246 is left
open, and this note is its hand-off. Line numbers were read on that branch,
with Rich 14.3.3 installed. Check them again before you edit. OPEN-246 was
fixed on 2026-12-29: "Fixed" below has the change, with line numbers read
on its own branch.

## How it must work

`Documentation/06-troubleshooting.md`, section "`run_tests` says "Running
tests was not permitted"", gives a narrower option than `--allow-shell`:
copy each refused command out of `.rudra/run/logs/permissions.jsonl` and add
it as `execute:<arg>*`. That works only if two things hold:

- the text the user copies is, byte for byte, the text the engine matches the
  rule against;
- that text still means the same thing after it is pasted into a TOML string
  and read back as a glob.

## How it works today, end to end

1. `shell/runner.py:168`: `command = shlex.join(resolved)`. On every OS the
   engine is asked about that shell-quoted string (`:72`), and the same
   string is what the audit log records as `arg` (`:75` deny, `:87` allow).
   `shlex.quote` leaves a word alone only if every character is in
   `[\w@%+=:,./-]`. Anything else is wrapped in single quotes, and an
   apostrophe becomes `'"'"'`. That includes a space, an apostrophe, `~`,
   `(`, and the backslash in every Windows path.
2. `permissions/audit.py:83`: `json.dumps(entry)`, with the default
   `ensure_ascii=True`. `"` and `\` are written `\"` and `\\`, and every
   non-ASCII character is written `\uXXXX`.
3. `permissions/rules.py:451`: an allow pattern is matched with
   `fnmatch.fnmatchcase` against each shell segment as written. It is not
   canonicalised, on purpose: `canonical_command`'s docstring (`:278-288`)
   explains that canonicalising drops information, so on the allow side it
   would grant consent the user never gave. `Documentation/09-permissions.md:149`
   says patterns are globs.
4. `config/layers.py:150`: `.rudra/config.toml` is parsed with `tomllib`. A
   parse error stops Rudra with `Configuration error: … invalid TOML — …`,
   which names the line and column.
5. `rudra audit` prints the same `arg`, decoded, at `cli.py:1143`
   (`console.print(text, emoji=False)`). It uses `cli.py:127`'s `Console()`,
   and the line itself is built at `permissions/audit_report.py:207`.

## How it fails

1. **OPEN-219, a retyped path (fixed).** The section's example rules used
   bare paths. A user who wrote their own path the same way got a rule that
   matched nothing whenever `shlex.quote` changes the path. The command was
   refused exactly as before (`source: auto-shell`), and nothing said the rule
   had missed. `tests/test_docs_permission_examples.py:103` made the same
   mistake: it put the raw `sys.executable` into the rule (`:106`). So it was
   red on any checkout whose path `shlex.quote` changes, such as this one
   (`God's-Stack`), and it would be red on every Windows machine.
2. **OPEN-247, an escape TOML does not have (fixed in the docs).** JSON and a
   TOML `"…"` string share `\"`, `\\` and `\uXXXX`. Exception: JSON writes a
   character outside the Basic Multilingual Plane (most emoji) as a surrogate
   pair, `\ud83d\ude00`. A byte of the path that is not UTF-8 reaches Python
   as a lone surrogate (argv is decoded with surrogateescape) and is written
   `\udcff`. TOML refuses both ("Escaped character is not a Unicode scalar
   value"), so Rudra stops on the config. That failure is loud. Writing one
   `?` in place of each such character works, because `?` matches any one
   character. A code fix cannot fully remove the case. `ensure_ascii=False`
   would write the emoji raw, which is fine, but a lone surrogate cannot be
   encoded. `handle.write` would raise `UnicodeEncodeError`, which is not an
   `OSError`, so `audit.py:84`'s `except OSError` would not catch it.
3. **OPEN-248, a glob character in the path (fixed in the docs).** The rule
   is a glob, so a copied `[1]` is a set that matches the character `1`,
   never the text `[1]`. A project in `/home/you/proj [1]` gets a copied rule
   that matches nothing, silently. Writing `[` as `[[]` fixes it. A `*` or `?`
   in the path still matches itself, and matches other text as well.
4. **OPEN-246, `rudra audit` wraps a long command (fixed 2026-12-29, see
   "Fixed" below).** Rich wraps the
   blocked row at the terminal width and puts a real newline in the output.
   At `COLUMNS=100` the replay's mypy command breaks after `-m `, so no single
   output line holds the whole command. A command copied from the terminal
   carries a line break. In a TOML `"…"` string that is a parse error. In a
   `'''…'''` string it becomes part of the pattern, and the rule silently
   matches nothing. The `arg` is printed decoded, so pasting it into a TOML
   `"…"` string also needs every `"` and `\` escaped by hand. No doc says to
   copy from `rudra audit`, and the troubleshooting section now says to copy
   from the file instead. Still, `rudra audit` is the obvious place to look,
   and its output is not copyable as-is.

## OPEN-246: what a fix could be (owner decides)

- `console.print(line, soft_wrap=True)` for the blocked rows. Rich then emits
  one line and leaves wrapping to the terminal. The replay's last case shows
  that Rich writes the whole command on one line at width 100. **Not
  verified:** whether a given terminal keeps a soft-wrapped line whole when
  it is copied. That depends on the terminal.
- Print each blocked `arg` on a line of its own, after its reason, so that a
  wrapped line holds nothing else.
- A flag that prints ready-to-paste TOML (`"execute:<arg>*"`, escaped for
  TOML, with `[` written as `[[]`). That one removes OPEN-247 and OPEN-248's
  hand work too.

## Fixed (OPEN-246, 2026-12-29)

The owner chose the first option on 2026-12-29. The third, a flag that
prints ready-to-paste TOML, is OPEN-262 and is not built. Branch
`open-246-audit-soft-wrap`, cut from `main` at `46ab66e`, with Rich 14.3.3.

**The change.** `rudra audit`'s `say()` prints every line with
`console.print(text, emoji=False, soft_wrap=True)` (`src/rudra/cli.py:1157-1166`).
Every line the command prints goes through it: the blocked and rejected
rows, and the lines that name the log path. `rudra log` has its own `say()`
(`cli.py:1069-1076`) and is not changed (OPEN-244 keeps the two separate).

**What `soft_wrap=True` does, read in the installed Rich.**

- `rich/console.py:1688-1695`: it sets `no_wrap=True`, sets
  `overflow="ignore"` and turns off `crop`.
- `rich/text.py:1227-1236`: with `overflow="ignore"`, `Text.wrap` keeps each
  line as it is. It does not divide the line, strip trailing whitespace past
  the width, justify it or truncate it.
- `rich/console.py:1742-1749`: with no crop, the segments go to the buffer as
  they are, not split and cropped to the width.

So Rich writes a line longer than the console's width whole. That holds on
a terminal and when stdout is a file. On a terminal, the terminal wraps the
line for display. The only justification these lines get is `"default"`, and
`Lines.justify` has no branch for it (`rich/containers.py:111-167`), so
justification was a no-op before the fix too.

**Measured: nothing else changed.** `soft_wrap_compare.py` (beside this note,
with its output in `soft_wrap_compare-output.txt`) runs the real `rudra
audit` in seven cases on four fixture projects. They cover every kind of
line the command prints: a blocked row, a rejected row, an approved or allowed count, the run
header, the run-less group, the unreadable-line footer, an unknown run, a
missing log and an unreadable log. Each runs piped at 80, 100 and 1000
columns and through a pseudo-terminal (`TERM=xterm-256color`, so Rich writes
its styles) at 100 and 1000 columns. That makes 35 captures. Before the fix,
16 of them wrapped. After it, all 35 are byte-identical to the pre-fix
capture at 1000 columns, where no line is long enough to wrap. Nothing
changed but the inserted newlines: no style, crop or justification.

**Not verified: copying from a terminal.** Rich now writes the whole line,
and the terminal wraps it on screen. Whether a selection across that visual
wrap copies as one line or with a line break depends on the terminal. That
cannot be settled offline, and nothing here claims it. A copy from
`permissions.jsonl` is still the documented route, and it still needs one
more step: `rudra audit` prints the `arg` decoded, so each `"` and `\` would
need escaping for a TOML `"…"` string (OPEN-262).

**Tests.** `tests/test_cli_audit.py`:
`test_a_blocked_command_longer_than_the_console_prints_on_one_line` (`:223`)
and `test_a_rejected_command_longer_than_the_console_prints_on_one_line`
(`:233`). Both failed before the fix and pass after it. CliRunner's console is
80 columns, measured 2026-12-29. That is because pytest's fd capture leaves
no terminal on fds 0-2 for Rich to measure (`rich/console.py:1011-1048`). With
`COLUMNS=200` exported, the same console measured 200. So
`_wider_than_the_console` (`:67`) pads the command past whatever width the
console has. With the fix reverted, both tests failed at 80 columns and at
`COLUMNS=200`. Two older tests undid the wrap by deleting whitespace from
the output, under a comment saying the console wraps:
`test_a_log_with_no_run_ids_points_at_all` (`:143`) and
`test_the_log_path_prints_as_written` (`:195`). They now assert the whole
sentence on one output line, and both failed before the fix.

**Docs.** `Documentation/06-troubleshooting.md:731-732` said that `rudra
audit` "wraps a long one across lines". The owner chose the new wording on
2026-12-29: "`rudra audit` lists the same commands, but prints them without
the file's escapes, so copy from the file."
`tests/test_docs_permission_examples.py` reads that section (`_section()`,
`:54-56`) for its TOML and JSON blocks and its `permissions.jsonl` mention
(`:164`). No test reads this sentence.

**The replay after the fix.** The COLUMNS=100 case now expects `True`, with
a comment that says why. Every case reads `as expected`:

```
OPEN-219: the bare path never matches; the logged spelling does
  logged arg body: '/home/you/a space/.venv/bin/python' -m pytest
  bare path rule (a space)                                   -> deny   [as expected]
  logged arg pasted into TOML (a space)                      -> allow   [as expected]
  logged arg body: '/home/you/it'\"'\"'s mine/.venv/bin/python' -m pytest
  bare path rule (it's mine)                                 -> deny   [as expected]
  logged arg pasted into TOML (it's mine)                    -> allow   [as expected]
  logged arg body: 'C:\\Users\\you\\todo\\python.exe' -m pytest
  bare path rule (C:\Users\you\todo)                         -> deny   [as expected]
  logged arg pasted into TOML (C:\Users\you\todo)            -> allow   [as expected]

OPEN-247: JSON's \ud800-\udfff escapes are not TOML
  logged arg body: '/home/you/\ud83d\ude00 apps/.venv/bin/python' -m pytest
  logged arg pasted into TOML                                -> config error: <project>/.rudra/config.toml: invalid TOML — Escaped character is not a Unicode scalar value (at line 4, column 29)   [as expected]
  each escaped character written as ?                        -> allow   [as expected]
  logged arg body: '/home/you/r\udcff/.venv/bin/python' -m pytest
  logged arg pasted into TOML                                -> config error: <project>/.rudra/config.toml: invalid TOML — Escaped character is not a Unicode scalar value (at line 4, column 30)   [as expected]
  each escaped character written as ?                        -> allow   [as expected]

OPEN-248: a rule is a glob, so a copied [ starts a set
  logged arg body: '/home/you/proj [1]/.venv/bin/python' -m pytest
  logged arg pasted into TOML                                -> deny   [as expected]
  the [ written as [[]                                       -> allow   [as expected]

OPEN-246: `rudra audit` wraps a long arg across lines
  COLUMNS=100: one output line holds the whole command       -> True   [as expected]
  COLUMNS=1000: one output line holds the whole command      -> True   [as expected]
  Rich soft_wrap=True at width 100 keeps it on one line      -> True   [as expected]
```

## What was not changed: the matcher

An allow rule still matches the command as written. A rule copied from the
file matches (replay, OPEN-219 cases), so the matcher is not what was wrong.
Making allow matching ignore quoting is an owner decision. For example, a
rule could be compared with the segment after `shlex.split` and a re-join
with spaces. That would newly allow commands whose argv differs from the one
the user named. `'/home/you/my apps/python' -m pytest` and
`/home/you/my apps/python -m pytest` would read the same, yet the second
runs `/home/you/my` with `apps/python` as its first argument.

## Replay

    PATH="$PWD/.venv/bin:$PATH" .venv/bin/python \
        scripts/evidence/open219-copying-a-refused-command-2026-12-28/replay.py

`output.txt` is its output on 2026-12-28, before OPEN-246's fix; its
COLUMNS=100 case reads `False` there. The output after the fix is under
"Fixed" below. Every case reads `as expected`; a `MISMATCH` means the
behaviour changed.
