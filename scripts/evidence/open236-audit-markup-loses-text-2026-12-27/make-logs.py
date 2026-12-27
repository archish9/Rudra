"""Write three small Rudra projects whose permission logs `rudra audit`
misprints or crashes on (OPEN-236). Lines are written by the real AuditLog,
except the hand-made run id, which only a tampered log can hold.

    .venv/bin/python scripts/evidence/open236-audit-markup-loses-text-2026-12-27/make-logs.py <dir>
    .venv/bin/rudra audit -d <dir>/bracket
    .venv/bin/rudra audit -d <dir>/rule-backslashes
    .venv/bin/rudra audit -d <dir>/surrogate-run --run nope
"""

import json
import sys
from pathlib import Path

from rudra.permissions.audit import AuditLog
from rudra.permissions.rules import Decision

root = Path(sys.argv[1])
ask = Decision("ask", None, "mode-default")

log = AuditLog(root / "bracket/.rudra/run/logs/permissions.jsonl", run_id="abc123def456")
log.record("execute", "grep -E '\\[0-9]+' app.log", ask, mode="ask", outcome="reject")
log.record("execute", "sed 's/\\[@x//' f", ask, mode="ask", outcome="reject")

log = AuditLog(root / "rule-backslashes/.rudra/run/logs/permissions.jsonl", run_id="abc123def456")
log.record("execute", "dir a", Decision("deny", "execute:dir*\\\\", "deny"), mode="ask", outcome="deny")
log.record("execute", "dir b", Decision("deny", "execute:dir*\\\\\\", "deny"), mode="ask", outcome="deny")

path = root / "surrogate-run/.rudra/run/logs/permissions.jsonl"
path.parent.mkdir(parents=True, exist_ok=True)
entry = {"ts": "2026-12-27T10:00:00Z", "tool": "execute", "arg": "x", "rule": None,
         "mode": "ask", "decision": "reject", "source": "prompt", "run": "r\ud83d"}
path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
print(f"wrote {root}/bracket, {root}/rule-backslashes, {root}/surrogate-run")
