"""OPEN-244 and OPEN-245 repro: `rudra log`'s own lines and `rudra verify`'s
report print text as Rich markup, so it prints differently from what it is.

Run from the repo root:

    PATH="$PWD/.venv/bin:$PATH" .venv/bin/python \
        scripts/evidence/open244-245-log-and-verify-markup-2026-12-28/replay.py

Each case prints the text it gave and what came out, then SAME or DIFFERS.
Every case DIFFERS on 2026-12-28 (`main` at 24d6238). OPEN-244's crash case
prints the exception instead of the output.
"""

import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from rich.console import Console

from rudra.verify.report import render
from rudra.verify.result import FAILED, Finding, StageResult, VerifyReport

RUDRA = Path(sys.executable).with_name("rudra")
EVENT = '{"kind":"tool_call","role":"coder","namespace":[],"index":1,"name":"x","payload":"{}","at":0.0}\n'


def verdict(given: str, out: str) -> str:
    return "SAME" if given in out else "DIFFERS"


def rudra_log(project: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "COLUMNS": "1000"}
    return subprocess.run(
        [str(RUDRA), "log", "-d", str(project), *args], capture_output=True, env=env
    )


print("OPEN-244: rudra log's own lines")
with tempfile.TemporaryDirectory() as tmp:
    project = Path(tmp) / "q\\[1]"
    transcripts = project / ".rudra" / "run" / "transcripts"
    # No transcripts yet: the "No transcripts in <dir>" line (cli.py:1072).
    project.mkdir()
    project = project.resolve()  # the spelling Rudra prints
    out = rudra_log(project).stdout.decode()
    print(
        f"  directory  {str(project)!r} -> {out.splitlines()[0][:200]!r}",
        verdict(str(project), out),
    )
    # A hand-named transcript, listed by "Known runs" (cli.py:1084).
    transcripts.mkdir(parents=True)
    (transcripts / "[bold]b.jsonl").write_text(EVENT, encoding="utf-8")
    out = rudra_log(project, "--run", "nope").stdout.decode()
    known = next(line for line in out.splitlines() if line.startswith("Known runs"))
    print(f"  known runs '[bold]b' -> {known!r}", verdict("[bold]b", known))
    # A typed --run holding a byte that is not UTF-8 (cli.py:1083).
    done = rudra_log(project, "--run", os.fsdecode(b"r\xff"))
    last = done.stderr.decode(errors="replace").strip().splitlines()[-2:]
    print(f"  --run b'r\\xff' -> exit {done.returncode}, {' '.join(last)!r}")

print("OPEN-245: rudra verify's report (verify/report.py:161, :163)")
# (label, finding, output_tail, the line it must print)
cases = [
    (
        "finding at line 100",
        Finding("tests/test_a.py", 100, "AssertionError"),
        "",
        "tests/test_a.py:100: AssertionError",
    ),
    ("finding, \\[", Finding("a.py", 3, "assert '\\[' == 'x'"), "", "a.py:3: assert '\\[' == 'x'"),
    (
        "finding, trailing \\",
        Finding("a.py", None, "ends in C:\\Users\\"),
        "",
        "a.py: ends in C:\\Users\\",
    ),
    (
        "tail, pytest frame",
        None,
        "tests/test_a.py:100: in test_x",
        "tests/test_a.py:100: in test_x",
    ),
    ("tail, regex", None, "grep -E '\\[0-9]+'", "grep -E '\\[0-9]+'"),
    ("tail, ESC", None, "ok\x1b[2J", "ok\\x1b[2J"),
]
for label, finding, tail, want in cases:
    stage = StageResult(
        name="test",
        outcome=FAILED,
        blocking=True,
        findings=(finding,) if finding else (),
        output_tail=tail,
    )
    console = Console(file=io.StringIO(), width=1000, color_system=None)  # as cli.py:127
    render(VerifyReport(passed=False, stages=(stage,), blocker=stage, escalate=False), console)
    out = console.file.getvalue()
    line = [row for row in out.splitlines() if row.strip()][-1].strip()
    print(f"  {label:20} {want!r} -> {line!r}", "SAME" if line == want else "DIFFERS")
