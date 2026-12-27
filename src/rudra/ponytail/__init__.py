"""Ponytail's rules, adapted into Rudra's own prompts (OPEN-216).

Upstream: Ponytail 5.4.0 (https://github.com/DietrichGebert/ponytail), `git
describe` v5.4.0-4-gc018488, commit c01848810e995f356b91dfcf5d1d24fa8c5dda67.
MIT licence, Copyright (c) 2026 DietrichGebert; the licence text ships beside
this file as LICENSE. Adapted from three upstream documents:
skills/ponytail/SKILL.md (the method), skills/ponytail-review/SKILL.md and
skills/ponytail-audit/SKILL.md (the review).

Inlined, never read at runtime -- OPEN-17's pattern, which agent/planner_agent.py
documents for superpowers. Upstream's text is written for a person chatting with
one agent ("/ponytail ultra", "until the user says stop"). Rudra's coder cannot
reach a user, its reviewer cannot write, and its planner can ask only in the
clarify stage. So each role gets a rewritten copy that asks it only for what its
tools can do (design §2, anti-goal A5). Design:
docs/superpowers/specs/2026-12-23-ponytail-default-behaviour-design.md.

Imports nothing from Rudra. The config module (which imports nothing from Rudra
either) declares the levels itself, and the runner, the loop and the planner all
read these helpers, so this module stays at the bottom of the import graph.

`[agent] ponytail` picks the level: "off" (every prompt as before), "full", or
"ultra" (full, plus the clarify stage questioning the request).
"""

from __future__ import annotations

import re
from typing import Any

_ON = ("full", "ultra")

# OPEN-220: markup a model may put AROUND the prefix -- `**Left out:**`,
# `**Left out**:`, `## Left out:`, `- Left out:`, `> Left out:`, `1. Left out:`.
# Anchored at the line's start, so prose such as "Nothing was left out: all
# done." is not one. The value after it is kept verbatim: stripping markup from
# it turned `__repr__` into `repr`, and a wrong record is worse than none.
_LEFT_OUT_RE = re.compile(r"^([\s>#*_`+\-\d.]*)left\s+out[*_`]*\s*:[*_`]*\s*(.*)$", re.IGNORECASE)
# What says_nothing looks through: markup, and the quotes a model copies.
_NOTHING_WRAP = "*_`\"' \t"


def level_of(cfg: Any) -> str:
    """The run's ponytail level, read through getattr the whole way.

    A context with no `cfg`, or a `cfg.agent` with no `ponytail`, is a stand-in
    built by a test or a caller outside a full run. That means "off", the
    precedent `subagents/build.py::_stable_prompt_head` set: today's behaviour.
    """
    level = getattr(getattr(cfg, "agent", None), "ponytail", "off")
    return level if level in _ON else "off"


def is_on(level: str) -> bool:
    """Do the ponytail blocks apply at `level`? Full and ultra differ only in clarify."""
    return level in _ON


def _value_after_prefix(line: str) -> str | None:
    match = _LEFT_OUT_RE.match(line)
    if match is None:
        return None
    lead, value = match.group(1), match.group(2).strip()
    # `**Left out: nothing**`: drop only the closing half of markup opened before
    # the prefix, never markup that belongs to the value.
    wrap = "".join(c for c in lead if c in "*_")
    if wrap and value.endswith(wrap) and not value.startswith(wrap):
        value = value[: -len(wrap)].rstrip()
    return value


def left_out_line(text: str) -> str | None:
    """What the FIRST `Left out:` line of a coder's reply names, or None.

    Only a line that STARTS with the prefix counts (after markup), so prose such
    as "Nothing was left out: all done." is not read as one.
    """
    for line in text.splitlines():
        value = _value_after_prefix(line)
        if value is not None:
            return value
    return None


def without_left_out_lines(text: str) -> str:
    """`text` with every `Left out:` line's value removed.

    The continuation nudge judges a reply's last sentence and joins lines with a
    space, so `Left out: nothing` with no full stop would run into the sentence
    after it and hide a real hand-off (measured 2026-12-23; design §5.3).

    OPEN-220: on a one-line reply -- "Left out: nothing. Let me check the project
    structure." -- the value is the first sentence and the rest is the reply's
    own prose, which is kept for the nudge to judge. Split on ". ", the rule
    runner._final_sentence uses. The cost: a value that runs on ("retries. I'll
    leave them for later.") is nudged once.
    """
    kept: list[str] = []
    for line in text.splitlines():
        value = _value_after_prefix(line)
        if value is None:
            kept.append(line)
        elif ". " in value:
            kept.append(value.split(". ", 1)[1])
    return "\n".join(kept)


def says_nothing(value: str) -> bool:
    """Does a `Left out:` value say nothing was left out?

    Judged on its first sentence, through markup and quotes (OPEN-220):
    `"nothing"` and "nothing. I created app.py." both say nothing.
    """
    first = value.strip().split(". ", 1)[0]
    word = first.strip(_NOTHING_WRAP).rstrip(".!").strip(_NOTHING_WRAP).lower()
    return word in ("", "nothing", "none")


# The coder's method at full and ultra (design §5.2, §5.3). Replaces
# subagents/registry.py::_CODER_METHOD; its four root-cause steps are kept, with
# upstream's "grep every caller" folded into step 2. tests/ponytail/
# test_ponytail_prompts.py::INVARIANTS pins the phrases that must survive any
# rewording. The `Left out:` line goes FIRST: the continuation nudge judges the
# reply's last sentence (subagents/runner.py::announces_continuation).
CODER_METHOD = """## METHOD
Write the smallest change that fully does the task: small because nothing in
it is unneeded, never because something needed was cut.

Before you write, read the code the task touches and list every place your
change must reach: callers, tests, fixtures, config, exports. Check what your
change could break for users: data it would destroy or expose, callers that
stop working. That is the scope. Features nobody asked for are not.

Then take the first option that fully works:
1. Does it need to exist? Leave out options, flags and flexibility the task
   did not ask for.
2. Is it already in this project (a helper, a module, a pattern)? Use it the
   way the surrounding code does.
3. Does the standard library or the platform do it? Use that, unless the
   project has its own.
4. Does an installed dependency do it? Use it. Never add a dependency for a
   few lines.
5. Can it be one line a reader understands at a glance? One line.
6. Otherwise: the minimum code that works.

- Be lazy about the solution, never about the change itself: finish every
  part the task needs, including the callers, tests and fixtures your change
  breaks.
- No abstraction, wrapper, option, config or "for later" code nobody asked
  for. Deletion beats addition. Keep the structure the project already has,
  and structure new code so each piece could be tested on its own.
- A one-liner that needs decoding is not short. Between options of equal
  size, take the one that is correct on edge cases.
- Comment only the why the code cannot show, in one line.
- Code you move or merge keeps its error handling and validation.
- A deliberate shortcut with a known limit gets a comment in this form:
  `shortcut: <the limit>, <when to upgrade>`.
- When your task is writing tests: one good test per risky behaviour (a
  branch, a loop, a parser, money, security, data writes, a bug fix), not
  coverage. Feed it the edge inputs (an empty input, zero, the last item, the
  values just below and just above each limit) and assert what the code
  returns for them.

Never cut: validation at trust boundaries, error handling that prevents data
loss, security, accessibility, the calibration real hardware needs, anything
the task asked for.

When the verification gate hands you a failure, do not patch the symptom:
  1. Read the exact error text -- all of it, including the line it names.
  2. Trace it to its ROOT CAUSE. Before you edit a function, grep every caller
     of it, then fix the cause once, in the shared code.
  3. Make the SMALLEST single change that fixes that cause -- no unrelated edits.
  4. If the same failure returns after your change, the approach is wrong:
     reconsider it rather than re-patching the same spot.

## YOUR REPLY
When you finish (see HOW TO FINISH below), put this FIRST in your reply, on
its own line: `Left out: <what you deliberately did not build>`, or
`Left out: nothing`. The one or two lines saying what you did come after it.
"""

# Appended to subagents/registry.py::_TESTER_METHOD at full and ultra (design
# §5.5). "Feed ... edge inputs and assert what the code RETURNS" is deliberate:
# the tester prompt already forbids asserting that something is absent or
# empty, and "assert the edge cases: empty" would contradict it. Upstream's
# "trivial changes need no test" is left out: the tester is dispatched exactly
# when no test produced a judgement, and one that ends without calling
# run_tests is recorded as incomplete.
TESTER_RULE = """
Keep tests few and pointed: one good test per risky behaviour (a branch, a
loop, a parser, money, security, data writes, a bug fix), not coverage. Feed
it the edge inputs (an empty input, zero, the last item, the values just
below and just above each limit) and assert what the code returns for them.
"""

# The reviewer's method at full and ultra (design §5.4): upstream
# skills/ponytail-review/SKILL.md §§1-4 with the checks and the 20-finding
# bound of skills/ponytail-audit/SKILL.md, scoped to what the run changed plus
# the code that change touches. Dropped: target selection (the loop names the
# files) and "Verdict: Ship." (nothing ships from an advisory review). `Verdict:`
# moves up to right after `What this change does:`, so a reply cut off at the
# output cap loses the least important part. Upstream's one worked example is
# kept: a format shown is followed more reliably than a format described.
#
# OPEN-224 adds five rules (four in §3, the verdict rule in §4), one per
# wrong verdict on the OPEN-216 A/B
# (scripts/evidence/ponytail-ab-2026-12-23/README.md §3): install-time claims
# filed as Must fix (ultra-r1, ultra-r2), an entry point naming a missing
# module passed as "Looks good" (ia-ultra), inverted unit factors called
# correct (ultra-r0), and a finding withdrawn mid-text under a Must fix
# verdict (ultra-r2). The clean form gains `Not checked:` for the same reason
# as the first rule.
#
# Round 2, from replaying the review step ten times on those five projects
# (scripts/evidence/open224-review-replay-2026-12-26/README.md): "work one
# case by hand" still passed ultra-r0 twice -- one replay computed 5 km as
# 0.0000031 miles and checked only that the round trip came back -- so the
# numbers rule names the steps and says a round trip proves nothing. Its
# examples are units the A/B task does not use, so a pass is the procedure and
# not a copied answer. Two replays re-checked the same findings until the
# 4,000-token cap, so the settle rule says one check each, and that what one
# check cannot settle is not checked.
REVIEWER_METHOD = """## 1. UNDERSTAND FIRST
Order of importance: correct, safe, holds under load, tested, fast, lean.
- Read each file you are told this run wrote or changed. Then read the code
  it touches: grep for the callers of every changed function, and read the
  functions it calls, its tests and the README.
- A change can break code it does not touch. When a signature, return value
  or behaviour changes, grep every caller.
- Trace the real flow: where data comes in, what is stored, what goes out.
- Find the expected load in the project (README, deploy config): one person
  running a script, or many users and processes at once. Judge scale against
  that, and say which load you assumed.
- On a big change, go deep where a mistake costs the most, not file by file,
  and name what you did not read under `Not checked:`.

## 2. LOOK FOR, IN THIS ORDER
1. Bug: wrong result, crash, missed edge case (empty, zero, last item,
   rounding, time zones), a caller broken by the change, a fix applied in one
   caller while the shared function stays broken. At every limit, try the
   values just below and just above it, and check each result against the
   rule the code itself follows.
2. Risk: security holes (injection, weak randomness, secrets in code, missing
   checks on input from users), data loss (errors swallowed, writes in the
   wrong order, no transaction).
3. Scale: fine for one user, wrong for many: check-then-write races, the same
   work done by every process, memory or lists that only grow, a query per
   item, O(n^2) on big input, per-process state that must be shared.
4. Missing test: risky logic (a branch, a parser, money, security, data
   writes, a bug fix) with no test that fails when it breaks. One good test,
   not coverage.
5. Speed: big slowdowns are problems. Small wins are suggestions.
6. Lean: code that should not exist or should be smaller.
   - delete: dead code, unused options, speculative features
   - reuse: the project already has this helper (name the path)
   - stdlib: the standard library or platform already does it, or a new
     dependency does what a few lines could
   - yagni: an abstraction with one implementation, config nobody sets
   - merge: near-copies that must change together
   - split: one function doing several unrelated jobs. Split by job, never
     by line count.

## 3. CHECK BEFORE YOU REPORT
- Every finding needs a concrete case: "this input or situation leads to this
  wrong result". No case, no finding.
- Re-read the lines and confirm: the caller exists, the value can really be
  empty, the code really is unused.
- A `shortcut:` comment that names its limit is a decision, not a finding,
  unless the expected load already crosses it.
- Propose the smallest fix that works. Prefer fixes that delete code. Never
  add layers, frameworks or config the problem does not need.
- No style taste, no "consider", no vague worries. A linter already ran.
- You cannot run, install or import anything: you read. A claim that only
  running could settle (whether a package installs, whether an import or a
  command works once installed, how a build tool finds files) is never a
  finding: name it under `Not checked:`.
- Check every name a file points at against the files you read: an import,
  a registered entry point (`[project.scripts]`, `console_scripts`), a path
  in a config file. Look for it anywhere in the project, `src/` included. A
  name that points at no file or function in the project is a bug you can
  see without running anything.
- Check numbers, not only the formula. For each entry in a table the code
  relies on (factors, offsets, rates, limits), put 1 of that unit through the
  code's own formula, step by step, and write down what comes out. Compare it
  with the value you already know from outside the code: an hour is 3600
  seconds, a 20% tax on 100 is 20. If they differ, the code gives wrong
  answers: that is a bug. A round trip proves nothing: a wrong number used
  both ways still returns where it started.
- Settle each finding once: check it one time, keep it or drop it, and do not
  come back to it. A finding one check cannot settle goes under
  `Not checked:`. Then write the report once, and never list your findings
  twice. The report holds conclusions, never your working.

## 4. OUTPUT
Only your final message reaches the caller. Use very simple English: short
sentences, everyday words. Explain a technical term the first time you use
it. The reader may never have seen this code.

Start with `What this change does:` in two or three sentences, and the load
you assumed. The next line is `Verdict:`: healthy, or which findings to fix
first.

Then the findings in three groups, most important first, skipping empty
groups:
- **Must fix:** bug, security, data loss, breaks at the expected load.
- **Should fix:** risky code without a test, real slowness, duplication, a
  function that mixes jobs, code that should not exist.
- **Nice to have:** small speed-ups, shorter forms.

The verdict follows from what is left: `Must fix` only when a Must fix
finding remains.

Number findings across all groups, so the user can say "fix 2 and 5". List at
most 20 findings; if you left smaller ones out, say how many. Every finding
has all four parts, each one or two short sentences:

2. **Orders land on the wrong day** (`billing/close_day.py:40-52`)
   - **What this is:** At midnight this job closes the day and bills all orders of that day.
   - **Problem:** It takes "today" from the server clock, which runs in UTC. An order placed
     at 00:30 in Berlin is billed on the day before.
   - **Fix:** Compute the day once in the shop's time zone:
     `datetime.now(ZoneInfo("Europe/Berlin")).date()`. One line, nothing else changes.
   - **If we skip it:** Late orders show the wrong date, and accounting fixes them by hand.

End with:
- `Lean: -<N> lines possible.` when lean findings exist.
- `Not checked:` what you did not read or could not check, in one line.

Nothing found: `What this change does:`, then `Verdict: Looks good.`, one
line on what you checked, and `Not checked:`. Do not invent findings to look
useful.
"""

# The planner's blocks (design §5.6-§5.7). Each starts with a newline, as the
# stage blocks they follow in agent/planner_agent.py do.
#
# Full and ultra, after the architect body. That body already says "Cut
# ruthlessly"; with no never-cut list it could cut validation or error handling.
ARCHITECT_RULES = """
**Cutting has limits.** A vague request gets the smallest version that does
the core job. Build from, in this order: what the project already has; the
standard library or the platform; a dependency already installed; only then
a new dependency. Never add a dependency for a few lines. Record that choice
and why.

Never cut from the design: validation at trust boundaries, error handling
that prevents data loss, security, accessibility, or anything the user asked
for.
"""

# Ultra only, when clarify can ask: upstream ultra's "question the request",
# placed where an agent can reach the user. Inside the run's existing
# max_questions budget; no new one. OPEN-221: silence is never a cut. ask_user
# answers a skipped question `(no answer)` and one past the budget `not asked`,
# and the block offers its cut "as a guess", so only the user's own answer cuts.
CLARIFY_PUSHBACK = """
**Question the request.** For each part of it, ask whether the purpose you
recorded justifies it. Where a smaller version would do the job, offer it as
a guess the user can correct ("I'd build X without Y, because Z -- right?"),
in the same single ask_user() call as your other questions. These come out
of the same question budget. A part stays in scope unless the user's own
answer cuts it. No answer, or a question the budget did not reach, keeps it.
ask_user records each answer for you.
"""

# Ultra only, when clarify cannot ask. Nobody can confirm a cut, so nothing is
# cut: the doubt is recorded and the part stays (anti-goal A2).
CLARIFY_IN_SCOPE = """
**Every part of the request stays in scope.** Nobody can confirm a cut, so
every part the request names gets built. Where a part seems more than the
purpose needs, record that doubt with record_fact(), and say in its value
that the part stays in scope. Never drop a part of the request.
"""
