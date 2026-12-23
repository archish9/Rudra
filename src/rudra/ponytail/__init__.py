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

from typing import Any

_ON = ("full", "ultra")

LEFT_OUT_PREFIX = "Left out:"

# Markup a model may wrap the line in: `**Left out:**`, `- Left out:`, `> Left out:`.
_LEAD_MARKUP = "*_->` \t"
_VALUE_MARKUP = "*_` \t"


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
    bare = line.strip().lstrip(_LEAD_MARKUP)
    if not bare.lower().startswith(LEFT_OUT_PREFIX.lower()):
        return None
    return bare[len(LEFT_OUT_PREFIX) :].strip(_VALUE_MARKUP)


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
    """`text` with every `Left out:` line removed.

    The continuation nudge judges a reply's last sentence and joins lines with a
    space, so `Left out: nothing` with no full stop would run into the sentence
    after it and hide a real hand-off (measured 2026-12-23; design §5.3).
    """
    return "\n".join(line for line in text.splitlines() if _value_after_prefix(line) is None)


def says_nothing(value: str) -> bool:
    """Does a `Left out:` value say nothing was left out?"""
    return value.strip().rstrip(".").strip().lower() in ("", "nothing", "none")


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
When you finish (see HOW TO FINISH below), the FIRST line of your reply is
`Left out: <what you deliberately did not build, or "nothing">`.
The one or two lines saying what you did come after it.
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
