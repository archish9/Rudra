"""Tests for rudra.filesystem.tree.project_tree.

project_tree replaces VirtualFileSystem.get_tree(), deleted in Step 2 (D7).
The contract: report file NAMES only, never read the content of a listed
file, and stay bounded by an explicit depth and entry cap.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from rudra.filesystem.tree import project_tree

requires_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")


def _write(root: Path, rel: str, content: str = "x") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def _init_repo(root: Path) -> None:
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "test")


@requires_git
def test_gitignored_paths_are_excluded(tmp_path: Path) -> None:
    # `logs/` is deliberately NOT one of tree.py's builtin skip dirs (unlike
    # `build/`, which _ALWAYS_SKIP_DIRS discards on its own since TODO.md
    # A1.26) -- otherwise this test would pass even with the gitignore
    # mechanism gutted. See TODO.md A1.28.
    _init_repo(tmp_path)
    _write(tmp_path, ".gitignore", "logs/\n")
    _write(tmp_path, "app.py")
    _write(tmp_path, "logs/artifact.o")

    lines = project_tree(tmp_path).splitlines()

    assert "app.py" in lines
    assert "logs/artifact.o" not in lines


def test_fallback_honors_gitignore_without_a_repo(tmp_path: Path) -> None:
    # No `git init` at all, so _git_listing returns None and the wcmatch
    # walk runs. Same expected output as the git path above. `logs/` again
    # chosen to not overlap the builtin skip set -- see TODO.md A1.28.
    _write(tmp_path, ".gitignore", "logs/\n")
    _write(tmp_path, "app.py")
    _write(tmp_path, "logs/artifact.o")

    lines = project_tree(tmp_path).splitlines()

    assert "app.py" in lines
    assert "logs/artifact.o" not in lines


def test_max_depth_drops_deeper_paths(tmp_path: Path) -> None:
    _write(tmp_path, "a/b/shallow.txt")
    _write(tmp_path, "a/b/c/d/e/f/deep.txt")

    lines = project_tree(tmp_path, max_depth=3).splitlines()

    assert "a/b/shallow.txt" in lines
    assert "a/b/c/d/e/f/deep.txt" not in lines


def test_max_entries_truncates_and_reports_remainder(tmp_path: Path) -> None:
    for index in range(20):
        _write(tmp_path, f"file_{index:02d}.txt")

    lines = project_tree(tmp_path, max_entries=5).splitlines()

    assert len(lines) == 6
    assert lines[-1] == "… 15 more entries omitted (cap: 5)"


@requires_git
def test_builtin_skips_apply_even_when_git_tracks_them(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    _write(tmp_path, "app.py")
    _write(tmp_path, ".rudra/run/PLAN.md")
    _write(tmp_path, "node_modules/pkg/index.js")
    _git(tmp_path, "add", "-f", "app.py", ".rudra/run/PLAN.md", "node_modules/pkg/index.js")

    lines = project_tree(tmp_path).splitlines()

    assert "app.py" in lines
    assert ".rudra/run/PLAN.md" not in lines
    assert "node_modules/pkg/index.js" not in lines


@requires_git
def test_gitignored_root_still_lists_its_own_files(tmp_path: Path) -> None:
    """A1.19 — a root that git ignores must still be listed.

    `git ls-files --cached --others --exclude-standard` exits **0 with empty
    stdout** here: the directory is inside a work tree, so git answers, and
    the answer is "nothing". That is a success, not a failure, so a fallback
    keyed on `is None` never fires and the directory reports as empty.
    """
    _init_repo(tmp_path)
    _write(tmp_path, ".gitignore", "playground/\n")
    _write(tmp_path, "playground/main.py")
    _write(tmp_path, "playground/src/mod.py")

    lines = project_tree(tmp_path / "playground").splitlines()

    assert "main.py" in lines
    assert "src/mod.py" in lines


def _assert_never_reads_content(tmp_path: Path, monkeypatch) -> None:
    """Shared body for the content-blindness guard.

    Guards both Path.read_text and Path.read_bytes (Finding 2) so a future
    regression that reads via either call trips the guard.

    The exemption is the **root .gitignore by exact path**, not by filename:
    `_gitignore_patterns` legitimately reads that one file, and nothing
    else. Exempting `self.name == ".gitignore"` would silently permit a
    future implementation that walks into nested .gitignore files (A1.21),
    which is a content read of a listed path.
    """
    _write(tmp_path, ".gitignore", "build/\n")
    _write(tmp_path, "app.py", "secret" * 1000)
    _write(tmp_path, "src/models.py")
    _write(tmp_path, "src/.gitignore", "*.tmp\n")

    root_gitignore = (tmp_path / ".gitignore").resolve()

    def _is_exempt(path: Path) -> bool:
        try:
            return path.resolve() == root_gitignore
        except OSError:
            return False

    real_read_text = Path.read_text
    real_read_bytes = Path.read_bytes

    def guarded_read_text(self: Path, *args, **kwargs):
        if not _is_exempt(self):
            raise AssertionError(f"project_tree read file content via read_text: {self}")
        return real_read_text(self, *args, **kwargs)

    def guarded_read_bytes(self: Path, *args, **kwargs):
        if not _is_exempt(self):
            raise AssertionError(f"project_tree read file content via read_bytes: {self}")
        return real_read_bytes(self, *args, **kwargs)

    real_open = Path.open

    def guarded_open(self: Path, *args, **kwargs):
        if not _is_exempt(self):
            raise AssertionError(f"project_tree read file content via open: {self}")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", guarded_read_text)
    monkeypatch.setattr(Path, "read_bytes", guarded_read_bytes)
    monkeypatch.setattr(Path, "open", guarded_open)

    lines = project_tree(tmp_path).splitlines()

    assert "app.py" in lines
    assert "src/models.py" in lines


def test_never_reads_the_content_of_a_listed_file_fallback(tmp_path: Path, monkeypatch) -> None:
    # No git repo, so _git_listing returns None and the wcmatch walk runs.
    _assert_never_reads_content(tmp_path, monkeypatch)


@requires_git
def test_never_reads_the_content_of_a_listed_file_git(tmp_path: Path, monkeypatch) -> None:
    # git ls-files answers directly; this must stay content-blind too —
    # it is the path that runs in every real repo.
    _init_repo(tmp_path)
    _assert_never_reads_content(tmp_path, monkeypatch)


def test_empty_or_missing_root(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    assert project_tree(empty) == "(empty project)"
    assert project_tree(tmp_path / "does_not_exist") == "(empty project)"


def test_build_output_dirs_are_never_listed(tmp_path: Path) -> None:
    """F1: without this, a Rust target/ fills the 300-entry budget and
    truncates away the source the planner needs to see."""
    _write(tmp_path, "Cargo.toml", "[package]")
    _write(tmp_path, "src/main.rs", "fn main() {}")
    _write(tmp_path, "target/debug/app", "binary")
    _write(tmp_path, "target/debug/deps/libfoo.rlib", "x")

    tree = project_tree(tmp_path)

    assert "src/main.rs" in tree
    assert "Cargo.toml" in tree
    assert "target" not in tree


def test_frontend_build_dirs_are_never_listed(tmp_path: Path) -> None:
    _write(tmp_path, "package.json", "{}")
    _write(tmp_path, "src/app/app.component.ts", "export class App {}")
    _write(tmp_path, ".next/cache/x", "x")
    _write(tmp_path, "dist/main.js", "x")
    _write(tmp_path, ".angular/cache/y", "y")

    tree = project_tree(tmp_path)

    assert "src/app/app.component.ts" in tree
    assert ".next" not in tree
    assert "dist/" not in tree
    assert ".angular" not in tree


def test_root_level_generic_build_dirs_are_still_hidden(tmp_path: Path) -> None:
    """TODO.md A1.29: root-anchoring must not regress the root-level case
    that A1.26 fixed -- `out/` at the project root is still build output."""
    _write(tmp_path, "package.json", "{}")
    _write(tmp_path, "src/app.ts", "export {}")
    _write(tmp_path, "out/bundle.js", "x")

    tree = project_tree(tmp_path)

    assert "src/app.ts" in tree
    assert "out/bundle.js" not in tree


def test_nested_generic_named_dirs_are_not_hidden(tmp_path: Path) -> None:
    """TODO.md A1.29: `out`, `build`, `dist`, `target`, `coverage` are only
    build output *by convention at the project root*. A nested `src/out/`
    is an ordinary source directory and must be listed, not silently
    dropped -- the pre-fix behavior made the agent plan to recreate files
    that already exist on disk."""
    _write(tmp_path, "package.json", "{}")
    _write(tmp_path, "src/out/writer.py")

    tree = project_tree(tmp_path)

    assert "src/out/writer.py" in tree


def test_pips_egg_info_is_hidden_from_the_walk(tmp_path: Path) -> None:
    """OPEN-226: `pip install -e .` writes `<package>.egg-info/`, at the root
    or under `src/`, and the ledger does not record it as the agent's work, so
    the listing a model is shown does not carry it either."""
    _write(tmp_path, "pyproject.toml", "[project]\nname = 'unitbox'\n")
    _write(tmp_path, "src/unitbox/__init__.py", "")
    _write(tmp_path, "src/unitbox.egg-info/PKG-INFO", "Metadata-Version: 2.1\n")
    _write(tmp_path, "unitbox.egg-info/SOURCES.txt", "src/unitbox/__init__.py\n")

    lines = project_tree(tmp_path).splitlines()

    assert "src/unitbox/__init__.py" in lines
    assert not [line for line in lines if "egg-info" in line], lines


@requires_git
def test_pips_egg_info_is_hidden_from_the_git_listing(tmp_path: Path) -> None:
    """The same answer when git lists the files: untracked and not ignored, as
    it is in a project whose `.gitignore` does not name it."""
    _init_repo(tmp_path)
    _write(tmp_path, "pyproject.toml", "[project]\nname = 'unitbox'\n")
    _write(tmp_path, "src/unitbox/__init__.py", "")
    _write(tmp_path, "src/unitbox.egg-info/PKG-INFO", "Metadata-Version: 2.1\n")

    lines = project_tree(tmp_path).splitlines()

    assert "src/unitbox/__init__.py" in lines
    assert not [line for line in lines if "egg-info" in line], lines


def test_skip_dirs_are_sourced_from_the_stack_registry() -> None:
    """Single source of truth: adding a stack must not require editing tree.py.

    Every registry skip-dir name is covered by one of tree.py's two skip
    mechanisms -- matched at any depth (`_ALWAYS_SKIP_DIRS`) or matched only
    at the project root (`_ROOT_ANCHORED_SKIP_DIRS`, TODO.md A1.29). Neither
    set alone is a superset of the registry any more, by design.
    """
    from rudra.filesystem.tree import _ALWAYS_SKIP_DIRS, _ROOT_ANCHORED_SKIP_DIRS
    from rudra.stacks import ALL_SKIP_DIRS

    assert ALL_SKIP_DIRS <= (_ALWAYS_SKIP_DIRS | _ROOT_ANCHORED_SKIP_DIRS)


# --- OPEN-81: the spelling the file tools answer in -------------------------


def test_a_listing_is_rendered_in_the_spelling_the_tools_answer_in(tmp_path):
    """`ls("/")` returns `/pytest.ini` and `glob` returns
    `/src/config/settings.py` -- measured against the pinned 0.7.4 backend
    with `virtual_mode=True`. `project_tree` emits the relative spelling,
    and the PROJECT FILES block was quoting it beside those results, which
    is one of the three spellings OPEN-81 was filed on.
    """
    from rudra.filesystem.tree import as_virtual_paths

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n")
    (tmp_path / "pytest.ini").write_text("[pytest]\n")

    lines = as_virtual_paths(project_tree(tmp_path)).splitlines()

    assert lines == ["/pytest.ini", "/src/app.py"]


def test_the_empty_project_sentence_is_not_turned_into_a_path(tmp_path):
    """`(empty project)` is prose. A leading "/" would make it a filename
    the model could try to read."""
    from rudra.filesystem.tree import EMPTY_PROJECT, as_virtual_paths

    assert as_virtual_paths(project_tree(tmp_path / "nope")) == EMPTY_PROJECT


def test_the_truncation_footer_is_not_turned_into_a_path(tmp_path):
    """The other sentence in a listing. `cli_repl.py` records what it cost
    the last time it was treated as an entry (CR-G11); this is the same
    line, one caller over."""
    from rudra.filesystem.tree import as_virtual_paths

    for i in range(6):
        (tmp_path / f"mod_{i}.py").write_text("x = 1\n")

    lines = as_virtual_paths(project_tree(tmp_path, max_entries=3)).splitlines()

    assert lines[:3] == ["/mod_0.py", "/mod_1.py", "/mod_2.py"]
    assert lines[3].startswith("… 3 more entries omitted")


def test_the_completer_and_the_prompt_block_agree_on_what_a_path_is(tmp_path):
    """One predicate, two callers. `cli_repl._project_files` carried its own
    copy of the marker until 2026-09-02; a reworded footer would have broken
    one of them silently, which is the shape CLAUDE.md's `is_build_output`
    note says needs a test rather than a comment.

    Pinned two ways: the predicate answers True for the footer `project_tree`
    really writes, and no caller spells the marker itself.
    """
    import inspect

    from rudra import cli_repl
    from rudra.filesystem.tree import is_truncation_footer

    for i in range(6):
        (tmp_path / f"mod_{i}.py").write_text("x = 1\n")

    footer = project_tree(tmp_path, max_entries=3).splitlines()[-1]

    assert is_truncation_footer(footer)
    assert not is_truncation_footer("mod_0.py")
    code = [
        line
        for line in inspect.getsource(cli_repl._project_files).splitlines()
        if not line.lstrip().startswith("#")
    ]
    assert "\u2026" not in "\n".join(code), "the completer spells the marker again"


# --- OPEN-116: a project that holds nothing to read -------------------------


@pytest.mark.parametrize(
    "names",
    [
        [],
        [".DS_Store"],
        [".mcp.json"],
        [".DS_Store", ".mcp.json"],
        ["Thumbs.db", "desktop.ini"],
    ],
)
def test_a_project_of_only_litter_holds_no_content(tmp_path: Path, names: list[str]) -> None:
    """The closed set: OS litter and the `.mcp.json` a Rudra setup leaves.
    Run `8f160d92c6da`'s project was `.DS_Store` and `.mcp.json`, and its
    planner spent 2191.3 s listing and reading them."""
    from rudra.filesystem.tree import holds_project_content, is_greenfield

    for name in names:
        _write(tmp_path, name)

    assert holds_project_content(project_tree(tmp_path)) is False
    assert is_greenfield(tmp_path) is True


@pytest.mark.parametrize(
    "rel",
    [
        "README.md",
        ".gitignore",
        ".env",
        "main.py",
        ".github/workflows/ci.yml",
        # Litter NAMES below the root are not in the set: the set is closed
        # and root-level, and a false "not greenfield" only keeps the tools.
        "src/.DS_Store",
        "sub/.mcp.json",
    ],
)
def test_any_other_file_is_project_content(tmp_path: Path, rel: str) -> None:
    """The other side, pinned as hard as the first (`.env`, `.gitignore` and
    `.github/` are project content -- the plan's own "do not" list)."""
    from rudra.filesystem.tree import holds_project_content, is_greenfield

    _write(tmp_path, ".DS_Store")
    _write(tmp_path, ".mcp.json")
    _write(tmp_path, rel, "")

    assert holds_project_content(project_tree(tmp_path)) is True
    assert is_greenfield(tmp_path) is False


def test_rudras_own_state_and_vcs_directories_are_not_content(tmp_path: Path) -> None:
    """`.rudra` and `.git` are skipped by the listing itself, so a project
    that `git init` and `rudra init` have both touched is still empty."""
    from rudra.filesystem.tree import is_greenfield

    _write(tmp_path, ".rudra/config.toml")
    _write(tmp_path, ".git/HEAD")
    _write(tmp_path, ".mcp.json")

    assert is_greenfield(tmp_path) is True


def test_a_file_deeper_than_the_listing_reaches_is_still_content(tmp_path: Path) -> None:
    """The listing stops at depth 5, so a project whose only file sits deeper
    reads as `(empty project)`. Greenfield is the one reading of that string
    that takes tools away, so it is confirmed without the depth cap."""
    from rudra.filesystem.tree import EMPTY_PROJECT, is_greenfield

    _write(tmp_path, "a/b/c/d/e/f.py")

    assert project_tree(tmp_path) == EMPTY_PROJECT
    assert is_greenfield(tmp_path) is False


def test_the_predicate_reads_either_spelling_of_a_listing() -> None:
    """The planner shows the virtual spelling (OPEN-81); the predicate must
    not care which one it is handed."""
    from rudra.filesystem.tree import EMPTY_PROJECT, holds_project_content

    assert holds_project_content("/.DS_Store\n/.mcp.json") is False
    assert holds_project_content(".DS_Store\n.mcp.json") is False
    assert holds_project_content("/.mcp.json\n/app.py") is True
    assert holds_project_content(EMPTY_PROJECT) is False


def test_a_truncated_listing_holds_content() -> None:
    """A footer means entries were omitted, and nothing omitted was looked at."""
    from rudra.filesystem.tree import holds_project_content

    assert holds_project_content("/.DS_Store\n… 3 more entries omitted (cap: 1)") is True


def test_the_listing_cap_lives_beside_the_listing() -> None:
    """One cap, two prompt blocks: the subagents' PROJECT FILES and the
    planner's PROJECT STRUCTURE (OPEN-116). The name the subagent module
    exports is the same object, not a second literal."""
    from rudra.filesystem.tree import TREE_MAX_ENTRIES
    from rudra.subagents import build

    assert build.TREE_MAX_ENTRIES is TREE_MAX_ENTRIES
