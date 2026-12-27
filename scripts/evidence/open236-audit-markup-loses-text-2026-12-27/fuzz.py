"""OPEN-236 repro: `rudra audit` prints some recorded text differently from
what was recorded. Seeded, so every run gives the same counts.

Run from the repo root:

    PATH="$PWD/.venv/bin:$PATH" .venv/bin/python \
        scripts/evidence/open236-audit-markup-loses-text-2026-12-27/fuzz.py

Each random string is put in every field position render_run prints (run id,
tool, arg, rule) and the printed lines are compared with what was recorded.
"""

import io
import random
import re

from rich.console import Console

from rudra.permissions.audit_report import AuditRecord, render_run

ALPHABET = ["\\", "\\", "[", "]", "/", "@", "#", ":", "=", "a", "b", "x", " "]
N = 20_000


def plain(lines: list[str]) -> list[str]:
    console = Console(file=io.StringIO(), width=10_000, color_system=None)
    for line in lines:
        console.print(line, emoji=False)  # as cli.py::audit_command prints
    return [line.rstrip() for line in console.file.getvalue().split("\n")]


def expected(s: str) -> list[str]:
    return [
        f"Run {s} · time unknown · mode ask · 3 decisions",
        f"  --:--  execute  {s}  blocked by your rule: deny {s}",
        f"  --:--  execute  {s}",
    ]


def cause(s: str) -> str:
    if "\\[" in s:
        return "a backslash before a [ that starts no tag is dropped"
    if re.search(r"\\\\$", s):
        return "two or more trailing backslashes before [/dim]"
    return "other"


rng = random.Random(215)
wrong: dict[str, list[str]] = {}
for _ in range(N):
    s = "".join(rng.choice(ALPHABET) for _ in range(rng.randint(1, 12))).strip() or "a"

    def record(**changes: str) -> AuditRecord:
        base = dict(ts="", tool="execute", arg=s, rule=s, mode="ask", decision="deny", source="deny", run=s)
        return AuditRecord(**{**base, **changes})

    lines = plain(render_run(s, [record(), record(decision="reject", source="prompt"), record(decision="allow")]))
    if not all(want.rstrip() in lines for want in expected(s)):
        wrong.setdefault(cause(s), []).append(s)

print(f"{sum(map(len, wrong.values()))} of {N} strings print differently from what was recorded")
for name, examples in sorted(wrong.items()):
    print(f"  {len(examples):5d}  {name}   e.g. {examples[0]!r}")
