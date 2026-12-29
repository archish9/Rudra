"""Append-only JSONL record of every gated permission decision.

Written in every mode, including `auto`: an unattended run that keeps no
record of what it was allowed to do is exactly the run whose record matters
most.

Silent default-allow reads are deliberately NOT recorded. A run makes
hundreds, and including them stops the log being something a human skims
after a surprising run (spec §6.7).
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from rudra.permissions.rules import CONTROL_PLANE_TOOLS, READ_ONLY_TOOLS, Decision
from rudra.trace.redact import redact

_LOG = logging.getLogger(__name__)

PERMISSION_NEAR_MISS_KIND = "permission_near_miss"
"""The `kind` of the debug-log record written for every recorded decision
that carries a near miss (OPEN-249): an `execute:` allow rule that missed
the command only as written. One spelling, because it is what a maintainer
greps `debug-<id>.jsonl` for. A measurement of the gate, not something a
model did, so not a TraceEvent and not a NOTICE (CLAUDE.md §8a).
"""

# Noise is reads, not routine decisions. An earlier version silenced by
# SOURCE — anything allowed by the mode default — which emptied the log
# completely in auto mode, where every write is exactly that. That is the
# run whose record matters most, so the rule keys on the TOOL instead:
# reads and Rudra's own bookkeeping are silent, mutations never are.
SILENT_TOOLS = READ_ONLY_TOOLS | CONTROL_PLANE_TOOLS

# Outcomes that only a human can produce.
_HUMAN_OUTCOMES = frozenset({"approve", "reject"})


class AuditLog:
    """One JSONL file per project run tree."""

    def __init__(self, path: Path, *, run_id: str | None = None) -> None:
        self.path = Path(path)
        # The run's session id, stamped on every line so `rudra audit` can
        # tell one run from the next in a file appended across runs
        # (OPEN-215). None writes no `run` key at all, never `null`.
        self.run_id = run_id
        self._warned = False

    def _should_record(self, tool: str, outcome: str) -> bool:
        """Silent only for a read that was allowed. Everything else lands."""
        return not (outcome == "allow" and tool in SILENT_TOOLS)

    def record(
        self,
        tool: str,
        arg: str | None,
        decision: Decision,
        *,
        mode: str,
        outcome: str,
    ) -> None:
        """Append one decision.

        `outcome` is what happened; `decision.effect` is what the engine
        asked for. They differ precisely where a human intervened, which is
        the interesting case: effect "ask" with outcome "reject".
        """
        if not self._should_record(tool, outcome):
            return

        source = decision.source
        if source == "mode-default" and outcome in _HUMAN_OUTCOMES:
            source = "prompt"

        entry = {
            "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "tool": tool,
            "arg": arg,
            "rule": decision.rule,
            "mode": mode,
            "decision": outcome,
            "source": source,
        }
        if self.run_id is not None:
            entry["run"] = self.run_id
        # The allow rule that missed this command only as written (OPEN-249).
        # Like `run`: no near miss writes no key at all, never `null`.
        if decision.near_miss is not None:
            entry["near_miss"] = decision.near_miss
            _log_near_miss(entry)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")
        except OSError as exc:
            # Never abort a run over a log, and never swallow the failure.
            # Warned once so a broken path does not print on every call.
            if not self._warned:
                self._warned = True
                print(f"warning: could not write the permission audit log: {exc}", file=sys.stderr)


def _log_near_miss(entry: dict[str, str | None]) -> None:
    """One `permission_near_miss` record in the run's debug log.

    Written here, where the audit line is built, so every record site --
    `shell/runner.py`, `permissions/middleware.py` and the approval prompt --
    writes it without a copy of its own, and `decide` stays pure. Redacted
    where it is built: a command can carry a credential, and this file is
    what a user attaches to a public issue. Swallows its own failure.
    """

    def _clean(key: str) -> str | None:
        value = entry.get(key)
        return redact(value) if value is not None else None

    try:
        _LOG.debug(
            "near miss: %s",
            _clean("near_miss"),
            extra={
                "event": {
                    "kind": PERMISSION_NEAR_MISS_KIND,
                    "tool": entry.get("tool"),
                    "arg": _clean("arg"),
                    "near_miss": _clean("near_miss"),
                    "rule": _clean("rule"),
                    "mode": entry.get("mode"),
                    "decision": entry.get("decision"),
                    "source": entry.get("source"),
                }
            },
        )
    except Exception:  # noqa: BLE001 - bookkeeping may never end a run
        pass


__all__ = ["PERMISSION_NEAR_MISS_KIND", "SILENT_TOOLS", "AuditLog"]
