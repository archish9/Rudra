"""An allow rule that missed a command only as written, told to the USER (OPEN-249).

`PermissionEngine.decide` finds it (`rules.py::near_miss_rule`) and carries
the rule's text on `Decision.near_miss`. Past the engine it travels with the
command as Rudra spelled it -- the `arg` `permissions.jsonl` records -- as a
`NearMiss`, and three places show it: `rudra audit`, the `ask`-mode approval
prompt and `rudra verify`'s denied stage.

**No model is ever told.** A denied stage's `detail` becomes a task's note,
which the planner is shown and long-term memory keeps, so a `NearMiss`
rides in its own field everywhere and is never folded into a denial reason,
a stage detail, a note or a tool result.

The notice never says the rule matched: the unquoted reading it was tried
against can name a different program than the one the command runs. It
shows Rudra's own spelling and says "if". Imports nothing from Rudra.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NearMiss:
    """The allow rule that missed, and the command it missed, as recorded."""

    rule: str
    """The rule's text, as `permissions.jsonl`'s `near_miss` key holds it."""

    command: str
    """The command as the gate spelled it -- the logged `arg`."""


MEANT = "write the rule this way if this is the command you meant"
"""The owner's words (2026-12-29). Shown next to Rudra's spelling only."""


def notice_lines(rule: str, command: str) -> tuple[str, str]:
    """The notice as two plain lines: which rule missed, and Rudra's spelling.

    Plain text, never markup: both halves are recorded text, so every caller
    prints them as `rich.text.Text` through `printable`, whole (soft_wrap),
    so the spelling can be copied without a newline inside it (OPEN-246).
    """
    return (f"allow rule not matched: {rule}", f"{MEANT}: {command}")


__all__ = ["MEANT", "NearMiss", "notice_lines"]
