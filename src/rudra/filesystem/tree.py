"""Capped, names-only project listing for agent prompts.

Replaces VirtualFileSystem.get_tree(), deleted in Step 2 (TODO.md D7). The
VFS loaded every text file in the project into RAM to answer this one
question; project_tree answers it from filenames alone.

Listing strategy:
  1. `git ls-files --cached --others --exclude-standard` whenever git can
     answer. Git resolves .gitignore semantics itself — negations, leading
     `/`, `**`, trailing `/`, nested .gitignore files, global excludes —
     which is the direct fix for TODO.md A1.10.
  2. Otherwise — including when git succeeds but lists nothing — an
     os.walk + wcmatch pass over the root .gitignore.

Never reads the content of a listed file. The only file this module opens
is the root .gitignore, and only on the fallback path.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from wcmatch import glob as wcglob

from rudra.stacks import ALL_SKIP_DIR_SUFFIXES, ALL_SKIP_DIRS

EMPTY_PROJECT = "(empty project)"

# How many paths a prompt's project listing may show: the subagents' PROJECT
# FILES block and the planner's PROJECT STRUCTURE block (OPEN-116). Below
# project_tree's own 300 default on purpose: 300 paths is roughly 1,800 tokens
# paid on every call the coder makes -- 133 of them in run8 -- and the cap is
# the only thing that keeps this block off a large repository's every call.
# A constant rather than a config key because an inert key is worse than no
# key (CLAUDE.md 6); `tree_chars` in usage.json is what revises it.
TREE_MAX_ENTRIES = 150

# What a project may hold and still hold nothing an agent could read to learn
# about it (OPEN-116): OS litter, and the `.mcp.json` a Rudra setup leaves.
# CLOSED, and matched at the root only -- `.env`, `.gitignore` and `.github/`
# are the user's content, and an open rule such as "only dotfiles" would take
# the planner's read tools away on a project that has them. A name missing
# from here costs a stage's exploration calls; a name wrongly in here costs a
# planner that cannot read the code it is planning against.
NON_CONTENT_NAMES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini", ".mcp.json"})

# What `project_tree` appends instead of a path when it truncates. Two
# callers have to tell it apart from a real entry -- the `@` completer, which
# offered it as a completion and put the sentence in the user's prompt
# (CR-G11), and the PROJECT FILES block, which must not hand it a leading
# "/" and call it a file (OPEN-81). One predicate, so a reworded footer
# cannot break one of them silently.
_TRUNCATION_MARKER = "…"

_GIT_TIMEOUT_SECONDS = 5

# Applied on BOTH listing paths, so they hold even in a repo that tracks
# them. `.rudra` is Rudra's own state directory and must never appear in
# the model's view of the project. Build-output directories come from the
# stack registry so adding a language never requires editing this file
# (TODO.md D18, C11.1).
_RUDRA_SKIP_DIRS = frozenset({".git", ".rudra"})

# These five names are only build output *by convention at the project
# root* -- they are common English words that also occur as legitimate
# source directories at any other depth (`src/out/`, a Django app named
# `target`, ...). Matched at any depth they silently hide real source from
# the agent with no signal in the truncation footer (TODO.md A1.29).
# Skip them only when they are the first path segment.
_ROOT_ANCHORED_SKIP_DIRS = frozenset({"out", "build", "dist", "target", "coverage"})

# Unambiguous tool/VCS directories -- no legitimate project names a source
# directory `node_modules` or `.venv`. Matched at any depth.
_ALWAYS_SKIP_DIRS = (_RUDRA_SKIP_DIRS | ALL_SKIP_DIRS) - _ROOT_ANCHORED_SKIP_DIRS
_ALWAYS_SKIP_SUFFIXES = (".pyc",)

# Directory names matched by their ENDING, at any depth: pip's
# `<package>.egg-info/` (OPEN-226). From the registry, the same constant
# `verify/stubs.py::is_build_output` reads, so the listing a model is shown
# and the files the ledger records agree on it.
_ALWAYS_SKIP_DIR_SUFFIXES = ALL_SKIP_DIR_SUFFIXES

_WCMATCH_FLAGS = wcglob.GLOBSTAR | wcglob.NEGATE | wcglob.DOTGLOB


def project_tree(
    root: Path,
    *,
    max_depth: int = 5,
    max_entries: int = 300,
) -> str:
    """Return a capped, flat listing of the project's files — names only.

    Args:
        root: Project root directory.
        max_depth: Maximum number of path segments to keep. `pyproject.toml`
            is depth 1; `src/rudra/cli.py` is depth 3.
        max_entries: Maximum paths to list before truncating with a footer.

    Returns:
        One relative POSIX path per line, sorted, plus a truncation footer
        when entries were omitted. `"(empty project)"` when nothing matches.

    Note:
        When git lists nothing, the walk runs and therefore lists files git
        would have excluded. That is deliberate: in a directory where
        everything is ignored, "show the agent what is here" is the right
        answer, and it is what `VirtualFileSystem.get_tree()` did before
        this module replaced it. See TODO.md A1.19.
    """
    root = Path(root)
    if not root.is_dir():
        return EMPTY_PROJECT

    # `not entries`, not `entries is None`. Git exits 0 with no output when
    # the root is itself gitignored — a successful answer of "nothing" —
    # which is indistinguishable from an empty project and must still fall
    # through to the walk. See TODO.md A1.19.
    entries = _git_listing(root)
    if not entries:
        entries = _walk_listing(root, max_depth=max_depth)

    kept = sorted(
        {
            rel
            for rel in entries
            if not _is_always_skipped(rel)
            and rel.count("/") + 1 <= max_depth
            and (root / rel).is_file()
        }
    )
    if not kept:
        return EMPTY_PROJECT

    shown = kept[:max_entries]
    omitted = len(kept) - len(shown)
    lines = list(shown)
    if omitted:
        lines.append(f"… {omitted} more entries omitted (cap: {max_entries})")
    return "\n".join(lines)


def is_truncation_footer(line: str) -> bool:
    """Is this listing line the truncation footer rather than a path?

    See `_TRUNCATION_MARKER`. A blank line is not a path either, and every
    caller wants it out, so it answers True for one.
    """
    stripped = line.strip()
    return not stripped or stripped.startswith(_TRUNCATION_MARKER)


def as_virtual_paths(listing: str) -> str:
    """The same listing in the spelling `ls` and `glob` answer in.

    `project_tree` emits project-relative paths; every deepagents file tool
    answers in virtual-absolute ones -- `ls("/")` returns `/pytest.ini`,
    `glob` returns `/src/config/settings.py` -- because every backend is
    built `virtual_mode=True`. Showing the model both spellings of the same
    file is what OPEN-81 was filed on, so a prompt block quoting this
    listing quotes it the way the tools will.

    `EMPTY_PROJECT` and the truncation footer are sentences, not paths, and
    are returned untouched.
    """
    if listing == EMPTY_PROJECT:
        return listing
    return "\n".join(
        line if is_truncation_footer(line) else f"/{line.lstrip('/')}"
        for line in listing.splitlines()
    )


def holds_project_content(listing: str) -> bool:
    """Does this listing name anything besides `NON_CONTENT_NAMES`?

    Reads either spelling, relative or `as_virtual_paths`'. `EMPTY_PROJECT`
    holds nothing. A truncation footer answers True: entries were omitted,
    and nothing omitted was looked at.
    """
    if listing == EMPTY_PROJECT:
        return False
    for line in listing.splitlines():
        if not line.strip():
            continue
        if is_truncation_footer(line):
            return True
        if line.strip().lstrip("/") not in NON_CONTENT_NAMES:
            return True
    return False


def is_greenfield(root: Path) -> bool:
    """Does this project hold nothing to read (OPEN-116)?

    A planner stage on such a project is built without file tools, so this
    is the one reading of a listing that takes something away -- and the
    listing stops at depth 5, where a project whose only file sits deeper
    reads as `EMPTY_PROJECT`. That case is confirmed with no depth cap, and
    the second walk runs only when the first found nothing but litter.
    """
    if holds_project_content(project_tree(root)):
        return False
    return not holds_project_content(project_tree(root, max_depth=sys.maxsize))


def _is_always_skipped(rel_posix: str) -> bool:
    """True when any path segment is in the builtin skip set.

    `_ALWAYS_SKIP_DIRS` names, and names ending in `_ALWAYS_SKIP_DIR_SUFFIXES`,
    are matched at any depth. `_ROOT_ANCHORED_SKIP_DIRS`
    names are matched only as the first path segment -- see the module-level
    comment on that set for why.
    """
    parts = rel_posix.split("/")
    if any(part in _ALWAYS_SKIP_DIRS for part in parts):
        return True
    # A DIRECTORY name's ending, so `parts[:-1]` as `is_build_output` reads it:
    # a file that merely ends this way is listed, and recorded, by both.
    if any(part.endswith(_ALWAYS_SKIP_DIR_SUFFIXES) for part in parts[:-1]):
        return True
    if parts[0] in _ROOT_ANCHORED_SKIP_DIRS:
        return True
    return rel_posix.endswith(_ALWAYS_SKIP_SUFFIXES)


def _git_listing(root: Path) -> list[str] | None:
    """Paths from git, or None when git cannot answer.

    None covers every failure mode identically: git missing, root outside a
    work tree (exit 128), or the call timing out.
    """
    try:
        completed = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "ls-files",
                "--cached",
                "--others",
                "--exclude-standard",
                "-z",
            ],
            capture_output=True,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    if completed.returncode != 0:
        return None

    raw = completed.stdout.decode("utf-8", errors="replace")
    return [entry for entry in raw.split("\0") if entry]


def _walk_listing(root: Path, *, max_depth: int) -> list[str]:
    """Fallback listing: os.walk pruned by the root .gitignore and max_depth."""
    patterns = _gitignore_patterns(root)
    found: list[str] = []

    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        is_root = rel_dir == Path(".")

        # Bound the walk by construction rather than discarding over-deep
        # paths after traversing them. Nothing below a directory already at
        # max_depth can survive the depth filter. `Path(".").parts` is `()`,
        # so the root itself is depth 0.
        if len(rel_dir.parts) >= max_depth:
            dirnames[:] = []

        # Prune in place. wcmatch's `**/build` matches `build` but NOT
        # `build/artifact.o`, so pruning the directory is what actually
        # keeps an ignored subtree out — filtering files alone would not.
        # `_ROOT_ANCHORED_SKIP_DIRS` only prunes at the root; elsewhere those
        # names are ordinary source directories.
        dirnames[:] = [
            name
            for name in dirnames
            if name not in _ALWAYS_SKIP_DIRS
            and not name.endswith(_ALWAYS_SKIP_DIR_SUFFIXES)
            and not (is_root and name in _ROOT_ANCHORED_SKIP_DIRS)
            and not _matches((rel_dir / name).as_posix(), patterns)
        ]

        for name in filenames:
            rel = (rel_dir / name).as_posix()
            if _is_always_skipped(rel) or _matches(rel, patterns):
                continue
            found.append(rel)

    return found


def _gitignore_patterns(root: Path) -> list[str]:
    """Translate the root .gitignore into wcmatch patterns."""
    gitignore = root / ".gitignore"
    if not gitignore.is_file():
        return []

    patterns: list[str] = []
    for raw_line in gitignore.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        patterns.append(_to_wcmatch(line))
    return patterns


def _to_wcmatch(line: str) -> str:
    """Convert one .gitignore line into a wcmatch pattern.

    A pattern containing no `/` matches at any depth, so it gets a `**/`
    prefix. A leading `/` anchors to the root. A trailing `/` marks a
    directory, which the caller handles by matching the directory name.
    `!` negation is passed through — wcmatch's NEGATE flag consumes it.
    """
    negated = line.startswith("!")
    if negated:
        line = line[1:]

    line = line.rstrip("/")
    if line.startswith("/"):
        pattern = line.lstrip("/")
    elif "/" in line:
        pattern = line
    else:
        pattern = f"**/{line}"

    return f"!{pattern}" if negated else pattern


def _matches(rel_posix: str, patterns: list[str]) -> bool:
    if not patterns:
        return False
    return wcglob.globmatch(rel_posix, patterns, flags=_WCMATCH_FLAGS)
