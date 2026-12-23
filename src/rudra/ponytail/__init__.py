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
