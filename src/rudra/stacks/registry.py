"""The built-in stack profiles.

Adding a language is a data change here, not a design change. Deliberately
absent: Go, Java, Ruby, C# -- not requested (TODO.md D18).
"""

from __future__ import annotations

from rudra.stacks.profile import StackProfile

PYTHON = StackProfile(
    name="python",
    markers=("pyproject.toml", "setup.py", "requirements.txt"),
    # None, not ("pytest",): a bare executable name is not on PATH in a
    # project virtualenv Rudra did not activate, and is wrong outright for a
    # Django or stdlib-unittest project. resolve_test_command works it out
    # from the project's own layout. TODO.md A1.33(b).
    test_command=None,
    # None for both: the answer depends on the project's own layout -- a
    # virtualenv here, a declared devDependency for the Node family.
    # resolve_lint_command / resolve_typecheck_command work them out.
    lint_command=None,
    typecheck_command=None,
    skip_dirs=frozenset(
        {
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
            ".mypy_cache",
            ".venv",
            "venv",
            ".tox",
            "build",
            "dist",
        }
    ),
    # `pip install -e .` writes `<package>.egg-info/` under `src/` or at the
    # root, named after the package, so it is matched by its ending (OPEN-226).
    skip_dir_suffixes=(".egg-info",),
    specificity=10,
)

RUST = StackProfile(
    name="rust",
    markers=("Cargo.toml",),
    test_command=("cargo", "test"),
    # The only stack whose answer is fixed: both ship with the toolchain a
    # Rust project already requires.
    lint_command=("cargo", "clippy"),
    typecheck_command=("cargo", "check"),
    skip_dirs=frozenset({"target"}),
    specificity=10,
)

NODE = StackProfile(
    name="node",
    markers=("package.json",),
    test_command=None,  # read from scripts.test
    # eslint only when declared; no typechecker unless the project is TypeScript.
    lint_command=None,
    typecheck_command=None,
    skip_dirs=frozenset({"node_modules", "dist", "build", "coverage"}),
    specificity=10,
)

REACT = StackProfile(
    name="react",
    markers=("package.json",),
    dependency="react",
    test_command=None,
    lint_command=None,
    typecheck_command=None,
    skip_dirs=frozenset({"node_modules", "dist", "build", ".next", "out", "coverage"}),
    specificity=20,
)

ANGULAR = StackProfile(
    name="angular",
    markers=("angular.json",),
    requires=("package.json",),
    test_command=None,
    lint_command=None,
    typecheck_command=None,
    skip_dirs=frozenset({"node_modules", "dist", ".angular", "coverage"}),
    specificity=30,
)

PROFILES: tuple[StackProfile, ...] = (PYTHON, RUST, NODE, REACT, ANGULAR)

ALL_SKIP_DIRS: frozenset[str] = frozenset().union(*(p.skip_dirs for p in PROFILES))

# A tuple because `str.endswith` takes one; sorted so it is the same tuple on
# every run.
ALL_SKIP_DIR_SUFFIXES: tuple[str, ...] = tuple(
    sorted({suffix for p in PROFILES for suffix in p.skip_dir_suffixes})
)
