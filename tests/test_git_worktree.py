"""git/core worktree primitives against real repositories."""

from __future__ import annotations

from pathlib import Path

import pytest
from rich.console import Console

from rudra.config.loader import build_config
from rudra.git import core
from tests.conftest_git import AutoGate, git, head_sha, make_repo


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return make_repo(root)


@pytest.fixture
def env(tmp_path: Path) -> dict:
    return {
        "gate": AutoGate(tmp_path),
        "console": Console(),
        "cfg": build_config(tmp_path),
    }


def test_worktree_roundtrip(repo: Path, tmp_path: Path, env: dict):
    wt = tmp_path / "wt-1"
    assert core.worktree_add(repo, wt, **env) is True
    assert wt.is_dir()

    (wt / "a.py").write_text("x\n", encoding="utf-8")
    assert core.commit_all(wt, "add a.py", **env) is True

    result = core.merge(repo, "rudra-wt/wt-1", **env)
    assert result == core.MergeResult(ok=True, conflicted=False)
    assert (repo / "a.py").exists()

    assert core.worktree_remove(repo, wt, **env) is True
    assert not wt.exists()


def test_worktree_add_honours_explicit_branch(repo: Path, tmp_path: Path, env: dict):
    wt = tmp_path / "wt-2"
    assert core.worktree_add(repo, wt, branch="custom/b", **env) is True
    assert core.branch_exists(repo, "custom/b", **env)


def test_commit_all_returns_false_when_nothing_to_commit(repo: Path, tmp_path: Path, env: dict):
    wt = tmp_path / "wt-3"
    assert core.worktree_add(repo, wt, **env)
    assert core.commit_all(wt, "nothing", **env) is False


def _write_rudra_state(root: Path) -> None:
    """What a parallel task's gate leaves in its worktree: `.rudra/run/logs/`.

    The worktree is a fresh checkout, so in a repository that never committed
    `.rudra/.gitignore` nothing tells git to ignore these (OPEN-250).
    """
    logs = root / ".rudra" / "run" / "logs"
    logs.mkdir(parents=True)
    (logs / "verify.log").write_text(f"command: {root}/.venv/bin/python -m pytest\n", "utf-8")
    (logs / "tests.log").write_text("1 passed\n", encoding="utf-8")


def _committed_files(root: Path) -> list[str]:
    import subprocess

    shown = subprocess.run(
        ["git", "show", "--name-only", "--format=", "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    return shown.stdout.split()


def test_commit_all_leaves_rudras_own_state_out_of_the_commit(
    repo: Path, tmp_path: Path, env: dict
):
    """OPEN-250: only the task's work is committed, never Rudra's logs.

    A bare `git add -A` staged the worktree's `.rudra/run/logs/`, the merge
    made them tracked files in the user's branch, and the next sibling's
    merge failed on them.
    """
    wt = tmp_path / "wt-state"
    assert core.worktree_add(repo, wt, **env)
    _write_rudra_state(wt)
    (wt / "a.py").write_text("x = 1\n", encoding="utf-8")

    assert core.commit_all(wt, "task work", **env) is True

    assert _committed_files(wt) == ["a.py"]
    assert (wt / ".rudra" / "run" / "logs" / "verify.log").is_file()


def test_commit_all_has_nothing_to_commit_when_only_rudra_state_changed(
    repo: Path, tmp_path: Path, env: dict
):
    """A task that wrote no file of its own commits nothing (OPEN-250).

    A DONE task can leave its worktree clean (loop/parallel.py::_merge_back):
    an attempt's diff is measured from the attempt's own start, not from HEAD,
    so one that undoes an earlier attempt's writes changed a file and left
    nothing to commit. Rudra's logs alone are not work either.
    """
    wt = tmp_path / "wt-state-only"
    assert core.worktree_add(repo, wt, **env)
    before = head_sha(wt)
    _write_rudra_state(wt)

    assert core.commit_all(wt, "nothing of the task's", **env) is False
    assert head_sha(wt) == before


def test_merge_conflict_detected(repo: Path, tmp_path: Path, env: dict):
    wt = tmp_path / "wt-4"
    assert core.worktree_add(repo, wt, **env)

    (wt / "a.txt").write_text("from worktree\n", encoding="utf-8")
    assert core.commit_all(wt, "wt edit", **env)

    (repo / "a.txt").write_text("from main\n", encoding="utf-8")
    assert core.commit_all(repo, "main edit", **env)

    result = core.merge(repo, "rudra-wt/wt-4", **env)
    assert result.ok is False
    assert result.conflicted is True

    assert core.merge_abort(repo, **env) is True
    entries = core.status(repo, **env)
    assert entries is not None
    assert not [e for e in entries if "U" in (e.index, e.worktree)]
    assert (repo / "a.txt").read_text(encoding="utf-8") == "from main\n"


def test_merge_failure_without_conflict_is_not_conflicted(repo: Path, env: dict):
    result = core.merge(repo, "no-such-ref", **env)
    assert result == core.MergeResult(ok=False, conflicted=False)


def test_new_subcommands_are_not_read_only():
    for name in ("worktree", "merge", "commit", "add"):
        assert name not in core.READ_ONLY_SUBCOMMANDS


def test_head_returns_the_current_sha(repo: Path, env: dict):
    assert core.head(repo, **env) == head_sha(repo)


def test_head_none_outside_a_repository(tmp_path: Path, env: dict):
    bare = tmp_path / "not-a-repo"
    bare.mkdir()
    assert core.head(bare, **env) is None


def test_reset_hard_restores_a_prior_commit(repo: Path, env: dict):
    first = head_sha(repo)
    (repo / "b.txt").write_text("two\n", encoding="utf-8")
    git(repo, "add", "b.txt")
    git(repo, "commit", "-q", "-m", "second")
    assert head_sha(repo) != first
    assert (repo / "b.txt").exists()

    assert core.reset_hard(repo, first, **env) is True

    assert head_sha(repo) == first
    # `--hard` discards the working-tree file the undone commit introduced.
    assert not (repo / "b.txt").exists()


def test_reset_is_not_read_only():
    assert "reset" not in core.READ_ONLY_SUBCOMMANDS
