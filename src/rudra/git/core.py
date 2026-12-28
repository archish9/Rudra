"""Git, as a Python API.

The orchestrator calls these directly (no model in the loop) and Step 9's
reviewer will too. Exactly one of them is exposed to the model, as a tool --
see tools/git_tools.py -- because the model already has gated `execute`, and a new
tool only earns its place by parsing output or bounding it (Step 8 spec §5.1).

Read-only subcommands run with `read_only=True`. `auto_branch` alone fires
three of them before the planner starts, and prompting for
`git rev-parse --is-inside-work-tree` on every run would make the gate an
annoyance rather than a control. This is consistent with policy already in
force: reads are never gated (permissions/rules.py) and are never a floor
violation (permissions/floor.py). The set is fixed here, in Rudra's own
code -- no model-supplied argv ever enters it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rich.console import Console

from rudra.permissions.env import scrubbed_env
from rudra.shell.runner import CommandResult, run_gated
from rudra.state.paths import RUDRA_DIR_NAME

# git subcommands that only read. Rudra composes every one of these itself.
READ_ONLY_SUBCOMMANDS = frozenset({"rev-parse", "status", "log", "diff", "branch"})

# Rudra's own state, as a pathspec git applies to every diff (OPEN-147).
# `config.toml` may hold an `api_key`, `.rudra/.gitignore` leaves it tracked
# on purpose, and `diff` runs read_only -- past every rule and mode -- so a
# changed key line reached the reviewer's model. OPEN-117 hides the same set
# from every read tool (`state/paths.py::is_rudra_state`: any depth,
# case-folded); `top` anchors it at the repository root, so a project nested
# in a larger repository hides a sibling's state too.
STATE_EXCLUDE = f":(top,exclude,icase,glob)**/{RUDRA_DIR_NAME}/**"

# Generous, but not unbounded: `git log` over a large history is slow, and a
# hung git is still a hang. Not user-configurable -- [tools] test_timeout is
# for test suites, whose runtime genuinely varies by project.
GIT_TIMEOUT_SECONDS = 60

# NUL, so a commit subject containing a colon does not split into two fields.
_LOG_FORMAT = "%H%x00%an%x00%s"

_SLUG_SEPARATORS = re.compile(r"[^a-z0-9]+")

BRANCH_PREFIX = "rudra/"
WORKTREE_BRANCH_PREFIX = "rudra-wt/"

# Enough branches for any real run; needing more is not a naming collision,
# it is a sign auto_branch is being used wrongly.
_MAX_SUFFIX = 50


@dataclass(frozen=True)
class FileStatus:
    """One line of `git status --porcelain`."""

    index: str
    worktree: str
    path: str


@dataclass(frozen=True)
class Commit:
    sha: str
    author: str
    subject: str


@dataclass(frozen=True)
class BranchOutcome:
    """What auto_branch did, or the reason it did nothing.

    Skipping is a normal outcome, not an error. Exactly one field is set.
    """

    branch: str | None
    skipped_reason: str | None


def _parse_status(text: str) -> list[FileStatus]:
    """Porcelain lines to records. Shared by `status` and `is_clean`.

    The format is two status characters, a space, then the path -- so the
    path is everything from index 3 onward, and splitting on whitespace
    would lose any filename containing a space. A rename prints
    `old -> new`; the new name is what a caller acts on.
    """
    entries: list[FileStatus] = []
    for line in text.splitlines():
        if len(line) < 4:
            continue
        path = line[3:]
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        entries.append(FileStatus(index=line[0], worktree=line[1], path=_unquote(path)))
    return entries


def _unquote(field: str) -> str:
    """Decode git's C-quoting, which `.strip('"')` did not.

    `git status --porcelain` C-quotes any path needing it, so `café.py`
    arrives as `"caf\303\251.py"`. Stripping the quotes alone yielded the
    literal `caf\303\251.py`, which does not exist on disk -- so `rudra
    verify` handed a nonexistent path to the syntax stage, and in the loop
    `git_snapshot` digested an absent file, making a real edit invisible and
    every attempt read as "the coder wrote nothing" (the A1.66 class, on any
    project with a non-ASCII filename). filesystem/tree.py already gets this
    right by using -z (CR-E3).
    """
    if not (field.startswith('"') and field.endswith('"') and len(field) >= 2):
        return field
    inner = field[1:-1]
    try:
        # The octal escapes are UTF-8 BYTES, so decode the escapes to
        # latin-1 code points first, then reinterpret those bytes as UTF-8.
        raw = inner.encode("latin-1", "backslashreplace").decode("unicode_escape")
        return raw.encode("latin-1").decode("utf-8")
    except (UnicodeDecodeError, UnicodeEncodeError):
        return inner


def _is_users_change(path: str) -> bool:
    """Is this the user's work, rather than Rudra's own bookkeeping?

    Matched as a path component, not a prefix, so a file genuinely named
    `.rudra-notes.md` still counts as the user's.
    """
    return not (path == RUDRA_DIR_NAME or path.startswith(f"{RUDRA_DIR_NAME}/"))


def _run(
    project_path: Path,
    argv: list[str],
    *,
    gate: Any,
    console: Console,
    cfg: Any,
) -> CommandResult:
    return run_gated(
        ["git", *argv],
        cwd=project_path,
        gate=gate,
        console=console,
        timeout=GIT_TIMEOUT_SECONDS,
        env=scrubbed_env(cfg),
        read_only=bool(argv) and argv[0] in READ_ONLY_SUBCOMMANDS,
    )


def is_repo(project_path: Path, *, gate: Any, console: Console, cfg: Any) -> bool:
    result = _run(
        project_path, ["rev-parse", "--is-inside-work-tree"], gate=gate, console=console, cfg=cfg
    )
    return result.ok and result.stdout.strip() == "true"


def current_branch(project_path: Path, *, gate: Any, console: Console, cfg: Any) -> str | None:
    """The branch name, or None when HEAD is detached.

    `rev-parse --abbrev-ref HEAD` prints the literal string "HEAD" for a
    detached head, which is the case auto_branch must refuse.
    """
    result = _run(
        project_path, ["rev-parse", "--abbrev-ref", "HEAD"], gate=gate, console=console, cfg=cfg
    )
    if not result.ok:
        return None
    name = result.stdout.strip()
    return None if name in ("", "HEAD") else name


def is_clean(project_path: Path, *, gate: Any, console: Console, cfg: Any) -> bool:
    """Does the USER have uncommitted work?

    Rudra's own `.rudra/` is excluded, and that exclusion is load-bearing
    rather than tidy. `ensure_layout` creates the directory before the run
    starts, and D15 deliberately leaves `config.toml`/`AGENTS.md`/
    `project.json` untracked -- Rudra never edits the project's own
    .gitignore. So git reports `?? .rudra/` in a repository the user has not
    touched, and without this filter `auto_branch` would refuse to branch on
    essentially every real repository (TODO.md A1.55).

    Everything else still counts. Untracked build output is the user's
    problem to resolve before branching, exactly as before.
    """
    result = _run(project_path, ["status", "--porcelain"], gate=gate, console=console, cfg=cfg)
    if not result.ok:
        # Not a repository, or git refused. "Clean" would be a lie, and the
        # caller must not read a failure as permission to branch.
        return False
    return not any(_is_users_change(entry.path) for entry in _parse_status(result.stdout))


def status(
    project_path: Path,
    *,
    gate: Any,
    console: Console,
    cfg: Any,
    all_untracked: bool = False,
) -> list[FileStatus] | None:
    """Parsed `git status --porcelain`, including Rudra's own `.rudra/`.

    Unfiltered on purpose: this reports what git reports. `is_clean` is the
    one that asks the narrower question, "does the user have uncommitted
    work", and filters accordingly (A1.55).

    `all_untracked` adds `--untracked-files=all`, which lists untracked
    *files* instead of collapsing each untracked directory into one entry
    (A1.66). Off by default because the collapsed form is what a human
    reads in a status listing, and on for the loop, which diffs two
    snapshots and needs a write inside an already-seen directory to show
    up. It can be very large in a project with build output, so callers
    that enable it are expected to prune -- see loop/engine.py.
    """
    argv = ["status", "--porcelain"]
    if all_untracked:
        argv.append("--untracked-files=all")
    result = _run(project_path, argv, gate=gate, console=console, cfg=cfg)
    # None, not [] -- "git failed" and "nothing changed" are different
    # answers and the callers already distinguish them for the not-a-repo
    # case. Returning [] on a corrupt index, a `dubious ownership` refusal
    # that still lets rev-parse through, or an ENOMEM made `rudra verify`
    # scan zero files and report "all 5 stages ran clean" over an unexamined
    # tree, and made every loop attempt read as "the coder wrote nothing"
    # (CR-E12).
    return _parse_status(result.stdout) if result.ok else None


def diff(
    project_path: Path,
    *,
    gate: Any,
    console: Console,
    cfg: Any,
    path: str | None = None,
    staged: bool = False,
    max_lines: int = 400,
) -> str:
    """The working-tree diff, capped.

    Capping is the whole reason this exists rather than leaving `git diff`
    to raw `execute`: an uncapped diff is the easiest way to fill a 32B
    context (D6) with something the model cannot act on.
    """
    argv = ["diff"]
    if staged:
        argv.append("--staged")
    # Always a positive pathspec beside the exclusion: `:/` is the whole
    # tree, the scope a bare `git diff` has, and git before 2.13 refused an
    # exclude-only pathspec.
    argv.extend(["--", path or ":/", STATE_EXCLUDE])

    result = _run(project_path, argv, gate=gate, console=console, cfg=cfg)
    if result.denied:
        return f"git diff was not permitted: {result.denial_reason}"
    if not result.ok:
        return result.stderr.strip() or "git diff failed."

    return cap_diff(result.stdout, max_lines)


def cap_diff(text: str, max_lines: int) -> str:
    """Bound a diff to `max_lines`, saying how much was dropped.

    Shared, because git_tools.git_diff has a second branch -- the one for a
    path outside the project root -- that returned `result.stdout` raw. The
    module docstring says the tool earns its place solely by bounding
    output ("an uncapped diff is exactly what raw `execute` does badly"),
    and that branch did not (CR-B8).
    """
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text
    kept = "\n".join(lines[:max_lines])
    return f"{kept}\n\n[diff truncated: {len(lines) - max_lines} more lines]"


def log(
    project_path: Path, *, gate: Any, console: Console, cfg: Any, count: int = 10
) -> list[Commit]:
    result = _run(
        project_path,
        ["log", f"-n{count}", f"--format={_LOG_FORMAT}"],
        gate=gate,
        console=console,
        cfg=cfg,
    )
    if not result.ok:
        return []

    commits: list[Commit] = []
    for line in result.stdout.splitlines():
        parts = line.split("\x00")
        if len(parts) == 3:
            commits.append(Commit(sha=parts[0], author=parts[1], subject=parts[2]))
    return commits


def branch_exists(project_path: Path, name: str, *, gate: Any, console: Console, cfg: Any) -> bool:
    result = _run(
        project_path,
        ["rev-parse", "--verify", "--quiet", f"refs/heads/{name}"],
        gate=gate,
        console=console,
        cfg=cfg,
    )
    return result.ok


def branch_slug(task: str, max_length: int = 40) -> str:
    """A git-ref-safe slug for a task description.

    Trailing separators are stripped AFTER capping as well as before: a cap
    landing mid-separator would otherwise produce `rudra/foo-`, and a ref
    component ending that way is rejected.
    """
    slug = _SLUG_SEPARATORS.sub("-", task.lower()).strip("-")
    return slug[:max_length].strip("-") or "task"


def auto_branch(
    project_path: Path, task: str, *, gate: Any, console: Console, cfg: Any
) -> BranchOutcome:
    """Create `rudra/<slug>` before a run, when it is safe to.

    Opt-in via `[tools] auto_branch` and off by default (Step 8 spec S8.3):
    this mutates the user's repository before the model has done anything.

    Every precondition failure returns a reason and changes nothing. It
    never raises and never fails the run -- a user who cannot get a branch
    still wants their task done, on the branch they are already on.

    The clean-tree precondition is not fussiness: `git checkout -b` carries
    uncommitted changes onto the new branch, and fails outright where it
    would clobber. A dirty tree is the case most likely to surprise someone
    who ran Rudra in a repository they care about.
    """
    common = {"gate": gate, "console": console, "cfg": cfg}

    if not is_repo(project_path, **common):
        return BranchOutcome(None, "this is not a git repository")
    if current_branch(project_path, **common) is None:
        return BranchOutcome(None, "HEAD is detached")
    if not is_clean(project_path, **common):
        return BranchOutcome(None, "the working tree has uncommitted changes")

    base = f"{BRANCH_PREFIX}{branch_slug(task)}"
    name = base
    for suffix in range(2, _MAX_SUFFIX + 1):
        if not branch_exists(project_path, name, **common):
            break
        name = f"{base}-{suffix}"
    else:
        return BranchOutcome(None, f"every name from {base} to {base}-{_MAX_SUFFIX} is taken")

    result = _run(project_path, ["checkout", "-b", name], **common)
    if result.denied:
        return BranchOutcome(None, f"creating the branch was not permitted: {result.denial_reason}")
    if not result.ok:
        return BranchOutcome(None, result.stderr.strip() or "git checkout -b failed")
    return BranchOutcome(name, None)


def worktree_add(
    project_path: Path,
    worktree_path: Path,
    *,
    gate: Any,
    console: Console,
    cfg: Any,
    ref: str = "HEAD",
    branch: str | None = None,
) -> bool:
    """`git worktree add -b <branch> <path> <ref>`: an isolated checkout for one task.

    The branch defaults to `rudra-wt/<directory name>`, so the caller can
    derive it from the path it already holds.
    """
    name = branch or f"{WORKTREE_BRANCH_PREFIX}{Path(worktree_path).name}"
    result = _run(
        project_path,
        ["worktree", "add", "-b", name, str(worktree_path), ref],
        gate=gate,
        console=console,
        cfg=cfg,
    )
    return result.ok


def worktree_remove(
    project_path: Path,
    worktree_path: Path,
    *,
    gate: Any,
    console: Console,
    cfg: Any,
    force: bool = True,
) -> bool:
    argv = ["worktree", "remove"]
    if force:
        argv.append("--force")
    argv.append(str(worktree_path))
    return _run(project_path, argv, gate=gate, console=console, cfg=cfg).ok


def commit_all(worktree_path: Path, message: str, *, gate: Any, console: Console, cfg: Any) -> bool:
    """Stage everything but Rudra's state and commit it; False when there was nothing to commit.

    Nothing-to-commit is decided from `status --porcelain` after staging,
    not from git's message, which is localised and prints on stdout.

    Both commands carry `diff`'s pathspec: the whole tree minus `.rudra/`.
    A worktree is a fresh checkout, so in a repository that never committed
    `.rudra/.gitignore` (the state after `rudra init`, see `is_clean`) nothing
    ignores the logs a parallel task's gate writes there. A bare `add -A`
    committed them, the merge made them tracked files in the user's branch,
    and the next sibling's merge failed on them (OPEN-250).
    """
    common = {"gate": gate, "console": console, "cfg": cfg}
    if not _run(worktree_path, ["add", "-A", "--", ":/", STATE_EXCLUDE], **common).ok:
        return False
    pending = _run(worktree_path, ["status", "--porcelain", "--", ":/", STATE_EXCLUDE], **common)
    if not pending.ok or not pending.stdout.strip():
        return False
    return _run(worktree_path, ["commit", "-m", message], **common).ok


@dataclass(frozen=True)
class MergeResult:
    """Outcome of `merge`. `conflicted` is only ever True alongside `ok=False`."""

    ok: bool
    conflicted: bool


# Porcelain code pairs git prints for an unmerged path.
_UNMERGED_PAIRS = frozenset({"DD", "AU", "UD", "UA", "DU", "AA", "UU"})


def merge(project_path: Path, ref: str, *, gate: Any, console: Console, cfg: Any) -> MergeResult:
    """`git merge --no-edit <ref>`, telling a conflict from any other failure.

    A non-zero exit alone is not a conflict (unknown ref, dirty tree, a
    denied command). Conflict means git left unmerged paths behind.
    """
    common = {"gate": gate, "console": console, "cfg": cfg}
    result = _run(project_path, ["merge", "--no-edit", ref], **common)
    if result.ok:
        return MergeResult(ok=True, conflicted=False)
    entries = status(project_path, **common)
    conflicted = any(e.index + e.worktree in _UNMERGED_PAIRS for e in entries or [])
    return MergeResult(ok=False, conflicted=conflicted)


def merge_abort(project_path: Path, *, gate: Any, console: Console, cfg: Any) -> bool:
    return _run(project_path, ["merge", "--abort"], gate=gate, console=console, cfg=cfg).ok


def head(project_path: Path, *, gate: Any, console: Console, cfg: Any) -> str | None:
    """The commit `HEAD` points at, or None when git could not answer.

    Read-only (`rev-parse` is already in READ_ONLY_SUBCOMMANDS), so it runs
    past every rule and mode -- the parallel scheduler reads it before a
    merge to record the ref `reset_hard` would undo to.
    """
    result = _run(project_path, ["rev-parse", "HEAD"], gate=gate, console=console, cfg=cfg)
    if not result.ok:
        return None
    sha = result.stdout.strip()
    return sha or None


def reset_hard(project_path: Path, ref: str, *, gate: Any, console: Console, cfg: Any) -> bool:
    """`git reset --hard <ref>`: undo a regressed merge back to `ref`.

    Mutates the working tree, so `reset` is deliberately NOT a read-only
    subcommand -- it runs gated, like `merge` and `worktree`.
    """
    return _run(project_path, ["reset", "--hard", ref], gate=gate, console=console, cfg=cfg).ok


__all__ = [
    "BRANCH_PREFIX",
    "GIT_TIMEOUT_SECONDS",
    "READ_ONLY_SUBCOMMANDS",
    "BranchOutcome",
    "WORKTREE_BRANCH_PREFIX",
    "Commit",
    "FileStatus",
    "MergeResult",
    "auto_branch",
    "branch_exists",
    "branch_slug",
    "commit_all",
    "current_branch",
    "diff",
    "head",
    "is_clean",
    "is_repo",
    "log",
    "merge",
    "merge_abort",
    "reset_hard",
    "status",
    "worktree_add",
    "worktree_remove",
]
