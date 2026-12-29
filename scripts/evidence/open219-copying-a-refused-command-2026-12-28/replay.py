"""OPEN-219, OPEN-246, OPEN-247, OPEN-248 repro: copying a refused command from
`permissions.jsonl` into an `allow` rule, as `Documentation/06-troubleshooting.md`
("`run_tests` says "Running tests was not permitted"") tells the user to.

Run from the repo root:

    PATH="$PWD/.venv/bin:$PATH" .venv/bin/python \
        scripts/evidence/open219-copying-a-refused-command-2026-12-28/replay.py

Every case goes through the real code: `shell/runner.py::run_gated` asks a real
gate (`permissions.build_gate`, `mode = "auto"`, shell not opted in), which
writes the real `.rudra/run/logs/permissions.jsonl`. A rule is then written
into the project's `.rudra/config.toml` and read by the real config loader
(`config/loader.py::build_config`), and the engine decides the same command
again. No command is ever started: every one is refused before `Popen`.

Each case prints what it did and the decision. The expected result is on the
same line, so a changed behaviour shows as a mismatch.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

# The developer's own user-global config must not add rules to these projects.
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="xdg-config-")
for name in list(os.environ):
    if name.startswith(("RUDRA_", "OLLAMA_")):
        del os.environ[name]

from rich.console import Console  # noqa: E402
from rich.text import Text  # noqa: E402

from rudra.config.loader import ConfigError, build_config, reset_config  # noqa: E402
from rudra.permissions import build_gate  # noqa: E402
from rudra.shell.runner import run_gated  # noqa: E402

RUDRA = Path(sys.executable).with_name("rudra")
QUIET = Console(quiet=True)


def project(parent: Path) -> Path:
    root = parent / "todo"
    (root / ".rudra").mkdir(parents=True)
    (root / ".rudra" / "config.toml").write_text('[permissions]\nmode = "auto"\n', encoding="utf-8")
    return root


def refuse(root: Path, argv: tuple[str, ...]) -> str:
    """Ask the real gate about argv; return the `arg` body as it stands in the file."""
    reset_config()
    gate = build_gate(build_config(root), root)
    result = run_gated(argv, cwd=root, gate=gate, console=QUIET, timeout=5)
    assert result.denied, result
    line = (root / ".rudra/run/logs/permissions.jsonl").read_text(encoding="utf-8").splitlines()[-1]
    match = re.search(r'"arg": "((?:[^"\\]|\\.)*)"', line)
    assert match is not None, line
    return match.group(1)


def decide_with_rule(root: Path, toml_body: str, argv: tuple[str, ...]) -> str:
    """Write `allow = ["<toml_body>"]` into config.toml, load it, decide argv."""
    (root / ".rudra" / "config.toml").write_text(
        f'[permissions]\nmode = "auto"\nallow = [\n  "{toml_body}",\n]\n', encoding="utf-8"
    )
    reset_config()
    try:
        cfg = build_config(root)
    except ConfigError as exc:
        return f"config error: {exc}".replace(str(root), "<project>")
    gate = build_gate(cfg, root)
    return gate.engine.decide("execute", {"command": shlex.join(argv)}).effect


def case(label: str, got: str, expected: str) -> None:
    mark = "as expected" if got.startswith(expected) else f"MISMATCH (expected {expected})"
    print(f"  {label:58} -> {got}   [{mark}]")


def main() -> None:
    base = Path(tempfile.mkdtemp(prefix="open219-"))

    print("OPEN-219: the bare path never matches; the logged spelling does")
    for i, shape in enumerate(("a space", "it's mine", r"C:\Users\you\todo")):
        root = project(base / f"219-{i}")
        python = (
            f"/home/you/{shape}/.venv/bin/python" if "\\" not in shape else shape + r"\python.exe"
        )
        argv = (python, "-m", "pytest")
        body = refuse(root, argv)
        print(f"  logged arg body: {body}")
        case(
            f"bare path rule ({shape})",
            decide_with_rule(root, f"execute:{python} -m pytest*".replace("\\", "\\\\"), argv),
            "deny",
        )
        case(
            f"logged arg pasted into TOML ({shape})",
            decide_with_rule(root, f"execute:{body}*", argv),
            "allow",
        )

    print()
    print("OPEN-247: JSON's \\ud800-\\udfff escapes are not TOML")
    for i, python in enumerate(
        ("/home/you/\U0001f600 apps/.venv/bin/python", "/home/you/r\udcff/.venv/bin/python")
    ):
        root = project(base / f"247-{i}")
        argv = (python, "-m", "pytest")
        body = refuse(root, argv)
        print(f"  logged arg body: {body}")
        case(
            "logged arg pasted into TOML",
            decide_with_rule(root, f"execute:{body}*", argv),
            "config error",
        )
        fixed = re.sub(
            r"\\ud[89ab][0-9a-f]{2}\\ud[c-f][0-9a-f]{2}|\\ud[89a-f][0-9a-f]{2}", "?", body
        )
        case(
            "each escaped character written as ?",
            decide_with_rule(root, f"execute:{fixed}*", argv),
            "allow",
        )

    print()
    print("OPEN-248: a rule is a glob, so a copied [ starts a set")
    root = project(base / "248")
    argv = ("/home/you/proj [1]/.venv/bin/python", "-m", "pytest")
    body = refuse(root, argv)
    print(f"  logged arg body: {body}")
    case("logged arg pasted into TOML", decide_with_rule(root, f"execute:{body}*", argv), "deny")
    case(
        "the [ written as [[]",
        decide_with_rule(root, f"execute:{body.replace('[', '[[]')}*", argv),
        "allow",
    )

    print()
    print("OPEN-246: `rudra audit` wraps a long arg across lines")
    root = project(base / "246")
    argv = (
        "/home/you/it's mine/.venv/bin/python",
        "-m",
        "mypy",
        "--ignore-missing-imports",
        "--explicit-package-bases",
        ".",
    )
    refuse(root, argv)
    command = shlex.join(argv)
    for columns in ("100", "1000"):
        out = subprocess.run(
            [str(RUDRA), "audit", "--all", "-d", str(root)],
            capture_output=True,
            text=True,
            env={**os.environ, "COLUMNS": columns},
        ).stdout
        whole = any(command in line for line in out.splitlines())
        # True at both widths since OPEN-246's fix: `rudra audit` prints with
        # soft_wrap=True, so Rich writes every line whole. Before it, Rich
        # wrapped this row at 100 columns and no line held the whole command.
        case(f"COLUMNS={columns}: one output line holds the whole command", str(whole), "True")
    width = Console(width=100, file=open(os.devnull, "w"))
    with width.capture() as captured:
        width.print(
            Text(f"  12:00  execute  {command}  blocked: --auto runs no commands"), soft_wrap=True
        )
    case(
        "Rich soft_wrap=True at width 100 keeps it on one line",
        str(command in captured.get().splitlines()[0]),
        "True",
    )


if __name__ == "__main__":
    main()
