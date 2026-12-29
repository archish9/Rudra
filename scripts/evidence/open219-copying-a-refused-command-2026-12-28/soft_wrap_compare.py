"""OPEN-246: does soft_wrap change anything `rudra audit` prints but the wrap?

Captures the real `rudra audit` binary's output for seven fixture projects,
piped (stdout is not a terminal; COLUMNS 80, 100, 1000) and through a
pseudo-terminal (100 and 1000 columns, TERM=xterm-256color, so Rich writes its
styles). Run it once with the fix reverted and once with it, then compare:

    PY="$PWD/.venv/bin/python"
    S=scripts/evidence/open219-copying-a-refused-command-2026-12-28/soft_wrap_compare.py
    P=$(mktemp -d)    # the same projects for both captures: paths are printed
    git stash push src/rudra/cli.py && "$PY" "$S" capture "$P/before" "$P/projects"
    git stash pop && "$PY" "$S" capture "$P/after" "$P/projects"
    "$PY" "$S" compare "$P/before" "$P/after"

`compare` checks every capture taken after the fix against the capture taken
BEFORE it at 1000 columns, where no line is long enough to wrap. Equal bytes
mean soft_wrap changed nothing but the wrap: not a style, not a crop, not a
padding or justification. POSIX only (pty, termios).
"""

from __future__ import annotations

import fcntl
import json
import os
import pty
import select
import shlex
import struct
import subprocess
import sys
import tempfile
import termios
from pathlib import Path

RUDRA = Path(sys.executable).with_name("rudra")
LONG = shlex.join(
    [
        "/home/you/it's mine/.venv/bin/python",
        "-m",
        "mypy",
        "--ignore-missing-imports",
        "--explicit-package-bases",
        ".",
    ]
)
PIPED_COLUMNS = (80, 100, 1000)
PTY_COLUMNS = (100, 1000)
WIDE = 1000


def _line(decision, tool, arg, *, source, rule=None, mode="auto", run="r1"):
    entry = {
        "ts": "2026-12-27T14:03:00.000000Z",
        "tool": tool,
        "arg": arg,
        "rule": rule,
        "mode": mode,
        "decision": decision,
        "source": source,
    }
    if run is not None:
        entry["run"] = run
    return json.dumps(entry)


def _write_log(project: Path, rows: list[str]) -> None:
    logs = project / ".rudra" / "run" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "permissions.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")


def fixtures(base: Path) -> dict[str, tuple[Path, list[str]]]:
    """Every kind of line `rudra audit` prints, long and short."""
    full = base / "full"
    _write_log(
        full,
        [
            _line("deny", "write_file", ".env", source="deny", rule="write_file:.env"),
            _line("deny", "execute", LONG, source="auto-shell", rule="<auto:shell-not-opted-in>"),
            _line(
                "deny", "execute", "rm -rf /", source="floor", rule="<floor:catastrophic-command>"
            ),
            _line("deny", "execute", 'grep -E "\\[0-9]+" :100: x', source="auto-shell"),
            _line("reject", "execute", "git push origin main", source="prompt", mode="ask"),
            _line("reject", "execute", LONG + " src/" + "pkg/" * 20, source="prompt", mode="ask"),
            _line(
                "reject", "execute", 'git commit -m ":sparkles: add"', source="prompt", mode="ask"
            ),
            _line("approve", "write_file", "a.py", source="prompt", mode="ask"),
            _line("allow", "execute", "pytest -q", source="allow", rule="execute:pytest*"),
            _line(
                "allow", "execute", "pytest -q", source="allow", rule="execute:pytest*", run="r2"
            ),
            _line("deny", "execute", LONG, source="auto-shell", run=None),
            "{bad",
        ],
    )
    runless = base / "runless"
    _write_log(runless, [_line("deny", "execute", "x", source="deny", rule="execute:x", run=None)])
    missing = base / "missing-log-project-with-a-long-enough-name-to-wrap" / "q\\[1]"
    missing.mkdir(parents=True, exist_ok=True)
    unreadable = base / "unreadable" / "q\\[1]"
    (unreadable / ".rudra" / "run" / "logs" / "permissions.jsonl").mkdir(
        parents=True, exist_ok=True
    )  # a directory: reading it raises an OSError
    return {
        "all": (full, ["--all"]),
        "bare": (full, []),
        "run-r1": (full, ["--run", "r1"]),
        "unknown-run": (full, ["--run", "nope"]),
        "runless": (runless, []),
        "missing": (missing, []),
        "unreadable": (unreadable, []),
    }


def _env(xdg: str, **extra: str) -> dict[str, str]:
    dropped = {"COLUMNS", "LINES", "NO_COLOR", "FORCE_COLOR", "TERM", "COLORTERM"}
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("RUDRA_", "OLLAMA_")) and k not in dropped
    }
    env["XDG_CONFIG_HOME"] = xdg
    env.update(extra)
    return env


def piped(project: Path, args: list[str], columns: int, xdg: str) -> bytes:
    return subprocess.run(
        [str(RUDRA), "audit", "-d", str(project), *args],
        capture_output=True,
        env=_env(xdg, COLUMNS=str(columns), TERM="dumb"),
        check=False,
    ).stdout


def on_a_terminal(project: Path, args: list[str], columns: int, xdg: str) -> bytes:
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, columns, 0, 0))
    proc = subprocess.Popen(
        [str(RUDRA), "audit", "-d", str(project), *args],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=_env(xdg, TERM="xterm-256color"),
        close_fds=True,
    )
    os.close(slave)
    chunks = []
    while select.select([master], [], [], 10)[0]:
        try:
            data = os.read(master, 65536)
        except OSError:  # EIO once the child has closed the pty
            break
        if not data:
            break
        chunks.append(data)
    proc.wait(timeout=30)
    os.close(master)
    return b"".join(chunks)


def capture(out: Path, projects: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    xdg = tempfile.mkdtemp(prefix="xdg-config-")
    for name, (project, args) in fixtures(projects).items():
        for columns in PIPED_COLUMNS:
            data = piped(project, args, columns, xdg)
            (out / f"{name}.piped-{columns}.txt").write_bytes(data)
        for columns in PTY_COLUMNS:
            data = on_a_terminal(project, args, columns, xdg)
            (out / f"{name}.pty-{columns}.txt").write_bytes(data)
    print(f"captured into {out}")


def compare(before: Path, after: Path) -> None:
    names = sorted({path.name.split(".")[0] for path in before.iterdir()})
    same_everywhere = True
    for name in names:
        longest = max(
            len(line) for line in (before / f"{name}.piped-{WIDE}.txt").read_text().splitlines()
        )
        for kind, widths in (("piped", PIPED_COLUMNS), ("pty", PTY_COLUMNS)):
            wide = (before / f"{name}.{kind}-{WIDE}.txt").read_bytes()
            for columns in widths:
                was = (before / f"{name}.{kind}-{columns}.txt").read_bytes()
                now = (after / f"{name}.{kind}-{columns}.txt").read_bytes()
                same_everywhere &= now == wide
                print(
                    f"{name:11} {kind:5} {columns:>4} cols  longest line {longest:3}  "
                    f"before wrapped: {str(was != wide):5}  after == before at {WIDE}: {now == wide}"
                )
    print("every capture after the fix equals the unwrapped one" if same_everywhere else "DIFFERS")


def main() -> None:
    if len(sys.argv) == 4 and sys.argv[1] == "capture":
        capture(Path(sys.argv[2]), Path(sys.argv[3]))
    elif len(sys.argv) == 4 and sys.argv[1] == "compare":
        compare(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
