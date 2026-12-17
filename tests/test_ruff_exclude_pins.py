"""Guards OPEN-209 — ruff's multi-root walk descended into the gitignored
`scripts/out/` non-deterministically, so a lint error in a tracked-but-ignored
file appeared and disappeared between byte-identical runs.

Measured with ruff 0.15.8, `--no-cache` so the cache was not the variable:
`ruff check src/ tests/ scripts/` failed 4/12 and `ruff check scripts/ src/
tests/` failed 27/30, always on the same diagnostic (`F401 sys imported but
unused`, `scripts/out/open193-ab/gen_and_run_v2.py:49`). The root ORDER moved
the rate, which is what a race in the parallel directory walk looks like. The
shipped gate `ruff check src/ tests/` was 0/12 and was never affected.

It is an upstream defect and it is fixed above our pin: ruff 0.17.7 still
reports that F401 when the file is named explicitly, yet skips it in the walk
0/30 where 0.15.8 fails 27/30. The `exclude` entry is kept anyway because it is
correct on its own merits and version-independent: `scripts/out/` is generated
run output, gitignored at `.gitignore:229`, and ruff should no more walk it than
it walks the frozen corpora beside it in the same list.

**This test pins the config entry, not determinism.** A test asserting the walk
is deterministic cannot be written honestly — it would be a flake detector
sampling a race. The 30-run loop in the OPEN-209 close note is the measurement;
this is the guard that stops the entry being dropped.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = REPO_ROOT / "pyproject.toml"


def _ruff_excludes() -> list[str]:
    with PYPROJECT.open("rb") as handle:
        return tomllib.load(handle)["tool"]["ruff"]["exclude"]


def test_generated_run_output_is_excluded_from_ruff() -> None:
    """`scripts/out/` holds generated harness output and must not enter the walk."""
    assert "scripts/out" in _ruff_excludes(), (
        "pyproject.toml's [tool.ruff] exclude must list 'scripts/out'. Without it, "
        "ruff's multi-root walk descends into that gitignored subtree on some runs "
        "and not others, so `ruff check src/ tests/ scripts/` flakes. See OPEN-209."
    )


def test_the_excluded_subtree_is_the_one_git_ignores() -> None:
    """The exclude is only coherent while `.gitignore` agrees the subtree is output.

    If someone un-ignores `scripts/out/`, it has become real source and this
    exclude is then silencing code somebody wants linted.
    """
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "scripts/out/" in [line.strip() for line in gitignore], (
        "`.gitignore` no longer ignores scripts/out/, so it is no longer generated "
        "output and [tool.ruff] exclude should be reconsidered rather than kept"
    )
