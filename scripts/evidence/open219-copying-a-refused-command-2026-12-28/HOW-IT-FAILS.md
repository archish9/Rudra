# Copying a refused command into an `allow` rule (OPEN-219, OPEN-246, OPEN-247, OPEN-248)

Written 2026-12-28 on branch `open-219-allow-rule-quoted-path`, cut from `main`
at `28d8098`. OPEN-219, OPEN-247 and OPEN-248 are fixed on that branch, in
the docs and in `tests/test_docs_permission_examples.py`. OPEN-246 is left
open, and this note is its hand-off. Line numbers were read on that branch,
with Rich 14.3.3 installed. Check them again before you edit.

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
4. **OPEN-246, `rudra audit` wraps a long command (open).** Rich wraps the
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

`output.txt` is its output on 2026-12-28. Every case reads `as expected`; a
`MISMATCH` means the behaviour changed.
