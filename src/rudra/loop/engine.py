"""The loop: dispatch work, verify it, fix it, and decide when to stop.

The split this module exists to enforce (spec S9c.1): the model decides
what work exists and what to do next; Python decides when a task is done
and when to stop. C6.1 asked for an agent that owns the todo list; D9
forbids an LLM deciding termination. Both hold here because the ledger
tools cannot write DONE and this module is the only thing that can.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markup import escape

from rudra.context.middleware import cache_read_from, log_model_call, log_prompt
from rudra.context.usage import SUSPENDED_NOTICE_SECONDS, render_usage
from rudra.decide.gates import RecoveryAction, Triage, recovery_route, skip_clarify, triage
from rudra.filesystem import is_greenfield
from rudra.git.core import is_clean, is_repo, status
from rudra.llm.providers import effective_base_url
from rudra.loop.bounds import (
    CONVERGING,
    UNREADABLE,
    _exception_lines,
    convergence,
    failure_signature,
    tests_produced_no_judgement,
)
from rudra.loop.dependencies import (
    dependency_manifest_touched,
    local_module_names,
    missing_modules_in_text,
    missing_packages,
)
from rudra.loop.ledger import Ledger, Task, TaskStatus
from rudra.loop.regressions import INHERITED, PASSED, failure_keys, verdict_for
from rudra.loop.upgrade_guard import GuardDecision, detect_upgrade_intent, evaluate_guard
from rudra.memory.degrade import last_failure
from rudra.memory.entry import MemoryEntry, fit_content
from rudra.middleware.content_paths import (
    find_project_absolute_mentions,
    project_top_level,
)
from rudra.ponytail import left_out_line, says_nothing
from rudra.subagents import SubagentContext, run_subagent
from rudra.testing.project_env import ProjectEnvState, ensure_project_env
from rudra.trace.debug import prune_debug_logs
from rudra.trace.redact import redact
from rudra.verify import verify_project
from rudra.verify.stubs import is_build_output, project_files

_LOG = logging.getLogger("rudra.loop.engine")


class Outcome(StrEnum):
    """What running one task told the caller to do next."""

    DONE = "done"
    BLOCKED = "blocked"
    STOP_RUN = "stop_run"
    # The user pressed Ctrl-C (C9.3). Distinct from STOP_RUN because
    # nothing is wrong: the ledger is intact, the in-flight task is back
    # at PENDING, and `rudra --continue` picks up exactly here.
    CANCELLED = "cancelled"


@dataclass
class LoopContext:
    """Everything one run needs, assembled once.

    Bundled for the reason Gate and SubagentContext are: these must be the
    *same* objects across calls, the gate and its session grants
    especially.
    """

    subagents: SubagentContext
    project_path: Path
    console: Console
    cfg: Any
    paths: Any
    # The run's token tally. Optional: every 9c-era test builds a
    # LoopContext without one.
    usage: Any = None
    # The run's EndpointLimiter, or None. Shared by reference with
    # SubagentContext; optional for the reason `usage` is.
    limiter: Any = None
    # The run's MemoryStore, or None when it could not be built. Shared by
    # reference with SubagentContext -- one run, one palace handle. Optional
    # for the reason `usage` is.
    memory: Any = None
    # The run's ProjectKG, or None when it could not be built. Optional for
    # the reason `memory` is.
    kg: Any = None
    # What the gate was failing on when it last ran, as loop/regressions.py
    # keys (OPEN-23). Mutated by run_task, read by the next task, and
    # deliberately NOT persisted: a fresh process, `--continue` included,
    # starts empty. On the serial path a task worked before any gate has set
    # it inherits nothing, so every failure reads as new and the degraded mode
    # is the old blocking one. The parallel path seeds it from the main tree's
    # gate before each batch (`run_parallel_work`), so its first tasks can
    # inherit too.
    failure_baseline: frozenset[str] = frozenset()
    # Task ids whose known-bad upgrade the user chose to run anyway. In
    # memory, for `failure_baseline`'s reason: a fresh process asks again.
    overridden_upgrades: set[str] = field(default_factory=set)
    # The run's upgrade intent, detected ONCE from `ledger.request` (the user's
    # own words, not a planner-rephrased subtask); None when the run is not an
    # upgrade. In memory like the other run-scoped fields.
    upgrade_intent: Any = None
    # How many subagent runs in a row never produced a turn (OPEN-33).
    # Mutated by run_task, reset by any run that does produce one. Not
    # persisted, for the reason `failure_baseline` is not: a fresh process
    # starts at zero and gets its full budget, which is the safe direction.
    run_errors: int = 0
    # What this run has learned about the project's .venv (OPEN-120):
    # installs that failed, and whether building it was denied. Created on
    # first use by `_sync_project_env`, and not persisted, for
    # `failure_baseline`'s reason.
    project_env: Any = None
    # The three factories the optimistic parallel driver needs, all None in a
    # serial run (Task 9a). `None` is the switch: `_should_parallelize`
    # requires all three, so work() runs its serial body byte-identically
    # until create_main_agent wires them (Task 9b). Injected here rather than
    # built in the loop so loop/parallel.py is unit-testable with fakes.
    #
    # reroot(worktree_path) -> (backend, gate): a backend+gate rooted at one
    # worktree. make_worktree(task) -> Path: where a task's checkout goes.
    # run_main_gate() -> frozenset[str]: the main tree's current failure keys
    # (empty = green), read before and after a merge to catch a regression.
    reroot: Any = None
    make_worktree: Any = None
    run_main_gate: Any = None
    # The run's in-process DecisionEngine (laya), or None when the decision
    # layer is not wired. Built once at run setup (main_agent) and shared by
    # reference. None here means every laya gate falls back to today's path --
    # the safe direction, and what every pre-OPEN-176 test gets by default.
    decide: Any = None
    # Whether a human can answer a prompt this run (TTY + mode != auto). Needed
    # by the clarify gate (OPEN-176): a non-interactive run never skips clarify,
    # because clarify still records facts without asking. Defaults False so a
    # LoopContext built without it never skips -- the safe direction.
    interactive: bool = False


def _digest(path: Path) -> str:
    """A cheap content fingerprint, or "" when the file cannot be read.

    Unreadable and absent both yield "", which is what a deletion should
    look like to the comparison below.
    """
    try:
        with path.open("rb") as handle:
            hasher = hashlib.sha256()
            for chunk in iter(lambda: handle.read(65536), b""):
                hasher.update(chunk)
    except OSError:
        return ""
    return hasher.hexdigest()


def git_snapshot(context: LoopContext) -> dict[str, str] | None:
    """What git reports as changed, each path with a content fingerprint.

    None is a real answer the caller acts on: without git there is no way
    to tell what an attempt touched, so the gate falls back to scanning
    everything -- the same choice `rudra verify` makes.

    Two things here are A1.66, and they compound. **`all_untracked=True`**:
    plain porcelain collapses an untracked directory into one entry, so
    once a task has created `src/`, a later task writing `src/main.rs`
    adds no new entry. **The fingerprint**: a file that is untracked
    before and after an attempt appears identically in both listings even
    when its contents were rewritten -- which is exactly what a fix-loop
    retry does to code written in a greenfield repo. Under either one the
    diff comes back empty, the empty-diff guard reads that as "the coder
    wrote nothing", and real work is blocked. Measured on a greenfield
    Rust run: every task after the first blocked at 3 attempts, with its
    files on disk the whole time.

    Hashing is bounded by what git already reports and by the build-output
    pruning below, so this reads the changed files, not the project.

    That pruning is `verify.stubs.is_build_output`, which `project_files`
    calls too. It used to be a private copy here that matched `out`,
    `build`, `dist`, `target` and `coverage` at EVERY depth while both
    other copies applied A1.29's root-anchored split, so in a project that
    HAS a `.git` -- which no test run ever has -- `src/out/handler.py`
    never reached `files_touched` (OPEN-64).
    """
    gate = context.subagents.gate
    if not is_repo(context.project_path, gate=gate, console=context.console, cfg=context.cfg):
        return None
    entries = status(
        context.project_path,
        gate=gate,
        console=context.console,
        cfg=context.cfg,
        all_untracked=True,
    )
    if entries is None:
        # git failed. None means "no snapshot", which run_task already
        # handles -- returning {} would make the empty-diff guard read every
        # attempt as "the coder wrote nothing" (CR-E12).
        return None
    return {
        entry.path: _digest(context.project_path / entry.path)
        for entry in entries
        if entry.path and not is_build_output(entry.path)
    }


def tree_snapshot(context: LoopContext) -> dict[str, str]:
    """Every file in the project, each with a fingerprint.

    What `git_snapshot` is for a project that has no git, and it must mean
    the same thing (OPEN-63). This used to walk `source_files`, which keeps
    nine source suffixes, while `git_snapshot` prunes build output and
    nothing else -- so whether a file the coder wrote was recorded at all
    depended on whether the project had a `.git`, and no project Rudra has
    been run against has ever had one. run12's t1 wrote `requirements.txt`;
    its `files_touched` names `src/app.py` and `tests/test_app.py`, and t2
    -- whose brief WAS that file -- reported "the coder wrote nothing".

    The docstring here used to claim the two bounds were already the same
    ("plus `_is_build_output`"), which is how it survived: the tree path
    carried a second filter git has no equivalent of. `project_files` is
    now that same walk without it.

    A marker file therefore counts as a touch on both paths now. That does
    not weaken the empty-diff guard, because the branch it skips is not
    where the protection lives: `changed_files` scopes the syntax stage and
    the stub scan (verify/pipeline.py), so lint, typecheck and test are
    whole-project either way, and a gate that judged nothing routes to the
    tester rather than to DONE. Corrected 2026-09-17 (OPEN-123): this said
    the stub scan ONLY, and the syntax stage reads the same list.

    It is a whole-tree walk where the git path is a `git status` call, and
    that is the price of the answer: without it there is no answer at all,
    which is OPEN-13.
    """
    root = Path(context.project_path)
    return {path: _digest(root / path) for path in project_files(root)}


def attempt_snapshot(context: LoopContext) -> dict[str, str]:
    """The before/after fingerprint for one attempt. Never None.

    OPEN-13: `git_snapshot` returns None outside a repo, and the empty-diff
    guard in `run_task` was written as `before is not None and not
    files_touched` -- so in a project with no `.git` the guard never ran,
    an attempt that wrote nothing reached a gate with zero changed files,
    the gate passed it vacuously ("0 changed file(s) scanned"), and the
    task was marked DONE. Measured on the owner's 2026-08-24 run: two tasks
    `done`, `files_touched: []`, no file created.

    None was never a third state the caller wanted -- it was "ask the
    filesystem instead", which is what this does, once, in one place, so
    the before and the after cannot come from different sources.
    """
    snapshot = git_snapshot(context)
    return tree_snapshot(context) if snapshot is None else snapshot


def changed_since(context: LoopContext, before: dict[str, str] | None) -> tuple[str, ...]:
    """What this attempt touched.

    Read from git -- or from the tree, outside a repo -- rather than from
    the model. Asking the coder what it wrote invites a wrong answer at
    exactly the moment the answer matters, because it feeds 9a's stub scan.

    A path counts when it is new, gone, or its fingerprint moved. The last
    case is what makes a retry that rewrites an untracked file visible
    (A1.66).

    `before is None` still means "no snapshot was taken", and still answers
    with the whole project. Nothing in the loop passes it any more --
    `run_task` uses `attempt_snapshot`, which always has one -- but the
    contract is kept for callers outside it. It walks `project_files` for
    the reason `tree_snapshot` does (OPEN-63): "the whole project" and "the
    project's source files" were the same answer here, and they are not the
    same question.
    """
    if before is None:
        return project_files(context.project_path)
    after = attempt_snapshot(context)
    touched = {path for path, digest in after.items() if before.get(path) != digest}
    touched |= {path for path in before if path not in after}
    return tuple(sorted(touched))


def _record_touched(task: Task, touched: tuple[str, ...]) -> tuple[str, ...]:
    """Add one attempt's diff to what the task has touched; return the diff.

    `task.files_touched` is EVERY attempt's files, never the last one's
    (OPEN-123). Both call sites used to assign, so each attempt replaced the
    record: run `a04f89bd2ed6`'s t5 wrote two files on attempt 1, nothing on
    attempts 2 and 3, and went BLOCKED with `files_touched: []` -- the line
    CLAUDE.md 8a calls the highest-signal one in the folder, saying the
    opposite of what happened. That is 8a failure shape 4, one field over.

    The overwrite was also a gate defect, not only a record one: `_verify`
    hands this field to the gate, whose syntax stage and stub scan read
    nothing else, so a file attempt 1 broke and attempt 2 did not touch was
    judged by no stage that could see it. Reproduced: DONE, `def f(:` on disk.

    The diff is returned because the empty-diff guard must keep reading it.
    "Did THIS attempt write anything" is that guard's question, and the union
    answers "has any attempt", which after attempt 1 is always yes.
    """
    task.files_touched = tuple(sorted({*task.files_touched, *touched}))
    return touched


def _record_left_out(task: Task, text: str) -> None:
    """Append what a coder reply's `Left out:` line names (OPEN-216, design §5.3).

    Every reply is read, whatever the level: at `off` the coder is never asked
    for the line, so nothing is found and nothing is recorded.
    """
    value = left_out_line(text or "")
    if value is not None:
        task.left_out = (*task.left_out, value)


# What the coder reads on the attempt after one that changed no file (OPEN-259
# D2). The owner's words: do not reword.
CHANGED_NOTHING_LINE = (
    "Your previous attempt changed no file, so this task is not done. Write the work "
    "this task asks for. If it is already in place, change nothing and name the files "
    "that hold it."
)


# What a coder is told about a task added to fix named failures (OPEN-259 D1).
# The owner's words, 2026-12-30: do not reword. The `file:line` keys follow.
FIXES_HEADER = "This task is done only when these failures are gone:"


def _coder_prompt(
    task: Task,
    blocker_text: str = "",
    *,
    changed_nothing: bool = False,
    show_fixes: bool = False,
) -> str:
    prompt = (
        f"Task {task.id}: {task.description}\n\n"
        "Write every file this task needs. Stop when the task is complete."
    )
    if blocker_text:
        prompt += (
            "\n\nYour previous attempt did not pass verification. "
            "Fix exactly this, then stop:\n\n" + blocker_text
        )
    if changed_nothing:
        prompt += "\n\n" + CHANGED_NOTHING_LINE
    # The bar a task with `fixes` is judged against (OPEN-259 D1). The owner's
    # coder-text decision (2026-12-30) puts it in the first prompt, and says
    # "Later attempts already get the gate's own failure text". That holds
    # when the gate that declined the task failed. The attempt after one that
    # changed no file is also sent CHANGED_NOTHING_LINE, and over a gate with
    # no blocker `_empty_attempt` decides the failure text: a gate that judged
    # the tests clears it, so none is sent, and a vacuous one leaves it as it
    # was, which can be an earlier gate's text. Claude's call 6
    # (00-decisions.md) reads "first" as: while no gate has declined the task
    # in this `run_task` call (`rejected`), so a re-dispatch after a
    # given-back error still carries the list.
    if show_fixes and task.fixes:
        prompt += "\n\n" + FIXES_HEADER + "\n" + "\n".join(f"  {key}" for key in task.fixes)
    return prompt


def _tester_prompt(task: Task) -> str:
    files = ", ".join(task.files_touched) or "the code this project contains"
    return (
        f"The project has no tests covering recent work on: {files}\n\n"
        f"That work was: {task.description}\n\n"
        "Write tests for it, run them, and report what happened."
    )


# OPEN-93 Option D. Appended to the gate's own words when the test suite
# failed on a path that is the VIRTUAL spelling of a file this project really
# has. `_blocker_text` is otherwise verbatim on purpose -- a paraphrase is a
# worse input -- so this is an addition and never a replacement.
_TEST_PATH_NOTE = (
    '\n\nNote: this failure quotes "{spelling}", and this project really does '
    'hold that file at "{relative}". A leading "/" is correct as an argument '
    "to Rudra's file tools, which are rooted at the project -- but the test was "
    'run by a real interpreter, to which "{spelling}" is the MACHINE\'s root. '
    "{where}The code under test may be entirely correct; the path written into "
    "the test is not."
)


def _test_path_note(report: Any, project_path: Any) -> str:
    """The sentence that says a failing TEST, not the code, holds a bad path.

    Run `2cde3406f7d6` spent 1,348 s and three attempts here. The coder read
    the blocker, saw `tests/test_iphone15.py:14: AssertionError`, and rewrote
    480 lines of already-correct HTML -- twice -- because nothing in the
    blocker said the test's own string literal was the defect, and its task
    scoped it to the HTML file anyway (OPEN-93 4.3 is the ownership half,
    which this does not fix).

    Narrow deliberately, and every clause is a decline:

    * the TEST stage only -- a lint or typecheck failure quoting a path is a
      different problem;
    * a mention whose first segment names a real top-level entry of this
      project, so `/usr/bin/env` is left alone, and `/api/v1/users` too
      unless the project has an `api/` -- there only the last clause
      declines it (OPEN-141) (`find_project_absolute_mentions` -- the prose
      scanner, not the source one: the run's own pytest tail quotes the path
      on one line and not on the next, and only one of those two is a string
      literal);
    * and the file must ACTUALLY be there under the relative spelling. That
      last one is what makes the claim true rather than plausible: without
      it this would tell a coder its test was wrong about a file that really
      was missing.
    """
    blocker = report.blocker
    if project_path is None or blocker is None or blocker.name != "test":
        return ""
    root = Path(project_path)
    top_level = project_top_level(root)
    if not top_level:
        return ""
    haystack = "\n".join(
        [*(finding.message or "" for finding in blocker.findings), blocker.output_tail or ""]
    )
    for spelling in find_project_absolute_mentions(haystack, top_level):
        relative = spelling.replace("\\", "/").lstrip("/")
        try:
            if not (root / relative).exists():
                continue
        except OSError:  # pragma: no cover - unreadable path is a decline
            continue
        located = [finding.file for finding in blocker.findings if finding.file]
        where = f'The failing test is in "{located[0]}". ' if located else ""
        return _TEST_PATH_NOTE.format(spelling=spelling, relative=relative, where=where)
    return ""


def _blocker_text(report: Any, project_path: Any = None) -> str:
    """The gate's complaint, verbatim -- a paraphrase is a worse input.

    `project_path` is optional so every existing caller and test keeps its
    meaning: without it this is exactly the function it has always been, and
    with it the gate can also say when the TEST's path is what is wrong
    (OPEN-93).

    **A failing test stage quotes the runner's output, never its findings
    (OPEN-119).** Those findings are pytest's frame lines -- `path:line: in
    <func>`, `path:line: AttributeError` -- parsed out of this same tail
    (verify/pipeline.py's test stage), and not one of them carries the
    exception, which pytest prints on an `E` line the parser does not match.
    This used to list the findings and append the tail only when there were
    none, so a single frame suppressed the whole tail: run `a04f89bd2ed6`'s
    t5 was sent three frames twice as "fix exactly this", never read
    `NameError: name 'Column' is not defined`, and went BLOCKED having
    written nothing. Quoting the tail loses nothing, since every finding is
    a line of it, and needs no per-runner parser, since every runner's own
    words are in it. Other stages are unchanged: a typecheck finding line IS
    its message. `findings` themselves are untouched, and both the no-progress
    signature (loop/bounds.py) and the regression keys (loop/regressions.py)
    still read only them.
    """
    blocker = report.blocker
    if blocker is None:  # pragma: no cover - only called on a failure
        return ""
    lines = [f"{blocker.name} failed: {blocker.detail}".rstrip(": ")]
    if blocker.output_tail and (blocker.name == "test" or not blocker.findings):
        lines.append(blocker.output_tail)
    else:
        lines.extend(
            f"  {finding.file}:{finding.line}: {finding.message}" for finding in blocker.findings
        )
    return "\n".join(lines) + _test_path_note(report, project_path)


def _wrote_nothing_note(blocker_text: str, report: Any = None, project_path: Any = None) -> str:
    """Why an attempt changed no file, and WHICH of the cases it is.

    **This exact string has been the visible symptom of three unrelated
    defects in three consecutive runs**: a stale test the coder was not
    allowed to fix (OPEN-23), a delegation to an agent that could not do the
    work (OPEN-26), and work an earlier task had already completed
    (OPEN-27). Every time it sent the reader after a lazy coder, and every
    time the coder was behaving correctly. So it now says which.

    The substring "wrote nothing" is load-bearing -- the BLOCKED path below
    greps for it to avoid overwriting this note with an attempt count.
    """
    if report is not None and tests_produced_no_judgement(report):
        return (
            "the coder wrote nothing, and the project cannot confirm whether "
            "it needed to: no tests were collected, so a green gate proves "
            "nothing here. Write the work, or add a test that covers it."
        )
    if blocker_text:
        return f"the coder wrote nothing on a retry. It had been asked to fix:\n\n{blocker_text}"
    if report is not None and report.blocker is not None:
        gate = _blocker_text(report, project_path)
        return f"the coder wrote nothing, and the gate is failing:\n\n{gate}"
    return "the coder wrote nothing"


def _two_empty_note(reply: str, report: Any, project_path: Any = None) -> str:
    """Why a task is BLOCKED after two attempts in a row changed no file.

    The owner's note (a) for OPEN-259 D2, 2026-12-30: the headline, then the
    coder's last reply, then the gate's failure when the gate is red. The note
    is what consult_planner interpolates when it re-plans and what
    record_block_memory files in the palace (CR-C4), so it carries what the
    coder said rather than a count.

    The reply is its last 1,500 characters, and passes through `redact` first
    (Claude's call 4): the note reaches ledger.json, the palace and a
    planner's prompt, and a diagnostic never carries a secret (CLAUDE.md
    §8a). An empty reply is said, as `(no reply text)`. The gate quoted is the
    one the second empty attempt drew, the one failing now (call 5).

    "wrote nothing" stays in the headline: the loop and its tests key on it.
    """
    quoted = redact(reply or "").strip()[-1500:] or "(no reply text)"
    note = (
        "no progress: the coder wrote nothing on two attempts in a row.\n\n"
        "Its last reply:\n\n" + quoted
    )
    if report.blocker is not None:
        note += "\n\n" + _blocker_text(report, project_path)
    return note


def _inherited_note(report: Any, inherited: frozenset[str]) -> str:
    """Why a task passed while the suite is red (OPEN-23).

    Names the failures rather than counting them, for the reason
    `_blocker_text` quotes the gate verbatim: the next reader of this ledger
    wants to know WHICH file is red and whether anything owns it, and a
    number answers neither.
    """
    still = sorted(failure_keys(report) & inherited)
    listed = "\n".join(f"  {key}" for key in still)
    return (
        "passed: this task introduced no failure.\n\n"
        f"{len(still)} failure(s) were already failing before it ran and still are:\n"
        f"{listed}\n\n"
        "They belong to whatever task owns those files, not to this one."
    )


async def _sync_project_env(context: LoopContext) -> None:
    """Build or sync a Python project's .venv, off the event loop (OPEN-120).

    Before every gate run, because the gate is what reads it: once
    `.venv/bin/python` exists `stacks/detect.py` runs the tests under it,
    and the tester -- the one agent holding `execute` -- runs only after a
    gate. Off the loop for `_verify`'s reason: the event loop must not block
    on a subprocess with `test_timeout` seconds to run.

    That does not make Ctrl-C free. `asyncio.to_thread` cancellation cancels
    only the awaiting coroutine -- the worker thread keeps running the
    blocking `subprocess.communicate()` underneath it to completion, and
    `asyncio.run`'s shutdown joins that thread (up to `THREAD_JOIN_TIMEOUT`,
    300s in 3.12). So the await returns promptly, but a Ctrl-C during a long
    `venv`/pip install can appear to hang until that command finishes or its
    `test_timeout` expires -- and since this now also runs at the top of
    `work()`, that exposure is wider than `_verify`'s. The double-Ctrl-C hard
    exit (`cli.py::_cancel_on_sigint`) is the escape hatch for that wait.

    Never ends a run. An internal error degrades to the gate as it ran
    before OPEN-120, and pip still refuses to install outside a venv
    whatever happens here: that is the shell's environment, not this.
    """
    if context.project_env is None:
        context.project_env = ProjectEnvState()
    try:
        await asyncio.to_thread(
            ensure_project_env,
            context.project_path,
            gate=getattr(context.subagents, "gate", None),
            console=context.console,
            cfg=context.cfg,
            state=context.project_env,
            usage=context.usage,
            trace=getattr(context.subagents, "trace", None),
        )
    except Exception:  # noqa: BLE001 - a failed sync must not end the run
        _LOG.debug("syncing the project's .venv raised", exc_info=True)


def _env_sync_note(context: Any) -> str:
    """pip's output from a failed dependency install, for the blocker (OPEN-120).

    Beside the gate's text, never instead of it. A failure the install
    explains shows up as a missing module, and the coder -- which holds no
    shell -- can fix a bad pin in requirements.txt only if it is shown one.
    """
    failure = getattr(getattr(context, "project_env", None), "failure", "")
    if not failure:
        return ""
    return (
        "\n\nBefore this gate ran, installing the project's declared dependencies into "
        ".venv failed, so a missing module above may be that rather than the code. "
        f"pip said:\n{failure}"
    )


async def _verify(task: Task, context: LoopContext) -> Any:
    """Run the gate over what this task touched.

    Off the event loop, because verify_project reaches subprocess.Popen
    (shell/runner.py) with `[tools] test_timeout` -- 600 seconds by
    default. `_cancel_on_sigint` installs its handler with
    `loop.add_signal_handler`, whose callback only runs when the loop
    regains control, so a synchronous call here meant that during a ten
    minute pytest the first Ctrl-C did nothing AND the second press's
    `os._exit` -- the escape hatch whose whole purpose is that a hung
    cancel must not need a kill from another terminal -- was deferred
    just as long (CR-C5).
    """
    await _sync_project_env(context)
    return await asyncio.to_thread(
        verify_project,
        context.project_path,
        changed_files=task.files_touched,
        gate=context.subagents.gate,
        console=context.console,
        cfg=context.cfg,
    )


# Consecutive subagent runs that never happened before the run gives up
# (OPEN-33). A budget rather than a classifier: `subagents/runner.py`
# catches every exception and hands the loop a string, so "is this
# transient?" can only be answered by string-matching a provider's prose --
# which is a guess that breaks on the next provider. Whether the failure
# recurs is not a guess, and it is the thing the old code was asserting
# when it said an error "would recur on every remaining task".
#
# Three, because it must be small enough that a genuinely broken
# environment still stops in seconds. A build failure raises before any
# network call (llm/factory.py), so three of those cost nothing.
MAX_CONSECUTIVE_RUN_ERRORS = 3

# How many window refusals in a row a task is given before it is stopped (item
# 1b): the first retries fresh, the second is a BLOCK. Deliberately not shared
# with MAX_CONSECUTIVE_RUN_ERRORS -- a window overshoot that recurs after a fresh
# small-prompt retry is a task too heavy for the window, not a provider flap, so
# churning three full redos buys nothing.
MAX_CONTEXT_OVERFLOWS = 2

# How many served attempts in a row that change no file a task is given before
# it is BLOCKED (OPEN-259 D2, the owner, 2026-12-30: "Two empty in a row", like
# C6.5a's "same failure twice"). The first is a failed attempt and is retried;
# the second blocks, whatever budget is left. A given-back dispatch neither
# counts toward the run nor ends it; an attempt that changes a file ends it.
MAX_EMPTY_ATTEMPTS = 2

# The NOTICE name a window refusal is announced under (CLAUDE.md §8a). Paired
# with the per-role usage.json `context_overflows` counter.
CONTEXT_OVERFLOW_NOTICE = "context-overflow"


def _context_overflow_sentence(error: str) -> str:
    """The one-line `run_errors` record of a window refusal (item 1b).

    `error` already names the numbers -- the local PromptTooLong message carries
    the size and ceiling, and the server's ContextTooLong body carries the
    prompt and window -- so it is embedded verbatim rather than reparsed.
    """
    return f"the coder could not run: context overflow -- {error}"


def _context_overflow_block_note(error: str) -> str:
    """The BLOCKED note a window refusal leaves, read by the re-consult.

    Unlike `run_errors`, `note` is interpolated into consult_planner's prompt,
    so it says what a planner can act on: the task overshot the window twice, so
    it is likely too heavy and wants splitting.
    """
    return (
        f"context overflow: {error} Rudra retried once with a fresh prompt and it "
        "overshot the model's context window again, so this task is likely too "
        "heavy for the window and should be split into smaller tasks."
    )


def _notice_context_overflow(context: LoopContext, error: str) -> None:
    """Announce a window refusal on the trace sink (CLAUDE.md §8a).

    Defensive like every §8a writer: a run that did its work must not be
    reported failed because a NOTICE could not be written, and a stand-in
    context (several tests) carries no sink.
    """
    trace = getattr(context.subagents, "trace", None)
    if trace is None:
        return
    try:
        trace.notice(
            f"context overflow: {error}",
            role="coder",
            name=CONTEXT_OVERFLOW_NOTICE,
        )
    except Exception:  # noqa: BLE001 -- bookkeeping may never end a run
        _LOG.debug("context overflow not announced", exc_info=True)


def _record_run_error(
    task: Task,
    role: str,
    error: str,
    *,
    tools: Any = None,
    wrote: tuple[str, ...] | None = None,
) -> str:
    """Keep a subagent invocation that never happened (OPEN-46).

    Returns the sentence, so the coder path can also put it in `note`
    without the two spellings drifting.

    `run_errors` is a list for the reason `halts` is one, and the reason
    is the same failure: `note` is rewritten by every branch that finishes
    a task and cleared outright by the passing one, so an invocation the
    provider never served vanished exactly when the task later succeeded.
    run14 lost task t8 to an exhausted retry budget and its debug log,
    ledger and terminal held nothing about it afterwards.

    It is separate from `halts` because the two are different events: a
    halt is an invocation Rudra STOPPED, and this is one that never
    started. And it is recorded WITHOUT classifying the string -- asking
    "was this a retry exhaustion?" of a provider's prose is the guess
    MAX_CONSECUTIVE_RUN_ERRORS exists to avoid making.

    **Unless it did happen** (OPEN-130). `runner.py` reports a failure that
    struck mid-stream the same way as one before the first call, and run
    a4196786280d's t9 dispatch 2 made 50 tool calls and edited
    `tests/conftest.py` before its model call exhausted on 429 -- recorded
    "could not run", which sends a reader after a provider that never
    answered. `tools` is the invocation's own histogram, and a tool call is
    the evidence it ran: every write a coder makes is one. With a call, the
    sentence says the invocation stopped, how far it got, and what `wrote`
    -- its diff -- says it changed. `wrote=None` is "not measured", and then
    the sentence makes no claim about files at all.
    """
    calls = sum((tools or {}).values())
    if calls:
        changed = ""
        if wrote is not None:
            changed = f", having changed {', '.join(wrote) if wrote else 'no file'}"
        sentence = f"the {role} stopped mid-run after {calls} tool call(s){changed}: {error}"
        task.run_errors = (*task.run_errors, sentence)
        return sentence
    sentence = f"the {role} could not run: {error}"
    task.run_errors = (*task.run_errors, sentence)
    return sentence


# The tool whose absence means a tester did not do its job. Named here
# rather than inferred from the spec's `rudra_tools` tuple, because that
# tuple's ORDER is not a contract and "the first one" would silently follow
# an edit to it.
TESTER_TOOL = "run_tests"


def _called_nothing(result: Any, tool: str) -> bool:
    """Did this invocation demonstrably not call `tool`?

    False whenever the answer is unknown. `SubagentResult.tools` is None
    for a result nothing measured -- one built by hand, or a stand-in --
    and reading that as "called nothing" would fire this record on the test
    harness rather than on a run. `{}` is the other answer: it ran and
    called nothing (OPEN-98, and TODO.md's second watched habit).
    """
    tools = getattr(result, "tools", None)
    return tools is not None and tool not in tools


def _record_incomplete(task: Task, role: str, what: str) -> str:
    """Keep an invocation that ran, ended cleanly, and did not do its job.

    The THIRD member of `run_errors`' family, and the field is right for it
    for `_record_run_error`'s reason: `note` is rewritten by every branch
    that finishes a task, so anything landing there vanishes exactly when
    the task later succeeds.

    A separate sentence rather than `_record_run_error`'s, because that one
    asserts the invocation never started and here it did -- run
    `2cde3406f7d6`'s tester spent 180.4 s and 22 tool calls before it
    stopped, and a record claiming it "could not run" would send a reader
    hunting a provider outage that never happened (OPEN-98).

    It states what was OBSERVED and never what follows from it. The measured
    tester shelled out to `python3 -m pytest --co` and so did touch pytest;
    what it never did was call the tool that reports a verdict. "Ended
    without running the suite" would be a claim about the world, and this is
    a claim about the log.
    """
    sentence = f"the {role} ended without {what}"
    task.run_errors = (*task.run_errors, sentence)
    return sentence


def _record_halt(task: Task, result: Any, context: LoopContext) -> None:
    """Keep a subagent guard halt, and say it happened (OPEN-44).

    `task.note` used to be the only place this landed, and every branch
    that finishes a task rewrites that field -- the PASSING one clears it
    outright. So a halt survived exactly when the task ALSO failed, and
    vanished in the case a reader most needs it: run bf6be7525991 ended 6
    of 6 coder invocations on MAX_REPEATED_CALLS and its ledger, its
    terminal and its debug log all said nothing about any of them.

    `halts` is a separate field rather than a wider `note` for a reason
    the fix must not undo: `note` is interpolated verbatim into
    consult_planner's prompt and filed in the palace by
    record_block_memory (CR-C4), so it is read by a MODEL later. A halt is
    a fact about Rudra's machinery, not about the work.

    The console line is the same report review_once has made for the
    reviewer since OPEN-35 -- printed where it happens, because the run
    trace carries it at VERBOSE only (trace/render.py).
    """
    if not result.halted_reason:
        return
    task.halts = (*task.halts, result.halted_reason)
    context.console.print(
        f"[dim]{escape(result.name)} stopped early: {escape(result.halted_reason)}[/dim]"
    )


# How many gates per task per run may give their attempt back for failing only
# on undeclared packages (OPEN-161). The archive's worst task drew two (run
# `4989aefefacb` t1: sqlalchemy, then greenlet behind it). A cap and not
# unbounded, so a coder inventing a new missing package every attempt still
# ends; a coder that ignores the package ends sooner, on C6.5a's identical
# signature, which is why the plan's second guard was not built.
MAX_DEPENDENCY_GATES = 3

# The NOTICE a refunded gate is recorded under (CLAUDE.md §8a: the string a
# maintainer is told to grep for, spelled once).
DEPENDENCY_GATE_NOTICE = "dependency-gate"


# The NOTICE an exhausted fix budget is recorded under, with whether the last
# attempt was converging (OPEN-160). Spelled once, for 8a's grep.
FIX_BUDGET_NOTICE = "fix-budget"


# The NOTICE an attempt that changed no file is recorded under (OPEN-259 D2).
# Spelled once, for 8a's grep. Paired with the per-role usage.json
# `empty_attempts` counter.
EMPTY_ATTEMPT_NOTICE = "empty-attempt"


# The NOTICE a gate that still shows some of a task's `fixes` is recorded
# under (OPEN-259 D1). Spelled once, for 8a's grep. Paired with usage.json's
# run-level `fixes_still_failing` counter.
FIXES_STILL_FAILING_NOTICE = "fixes-still-failing"


# What `recheck_blocked` is told triggered it when the trigger is laya's gate
# re-run rather than the id of the task whose DONE triggered it: a recovery
# task (OPEN-259 D3) or the stale-failures consult's task (OPEN-296).
LAYA_RERUN = "laya's re-run"


# The NOTICE a re-check of a BLOCKED task is recorded under (OPEN-259 D3).
# Spelled once, for 8a's grep. Paired with usage.json's run-level `rechecks`
# and `rechecks_passed` counters.
RECHECK_NOTICE = "recheck"


# The NOTICE a run whose breakdown stage declared no task is recorded under
# (OPEN-189). Spelled once, for 8a's grep -- the maintainer greps this to find
# the 46-minute, zero-task, no-provider-error loss the fix converts to a retry.
NEVER_PLANNED_NOTICE = "never-planned"


def _note_empty_attempt(task: Task, context: LoopContext, report: Any, *, in_a_row: int) -> None:
    """Count an attempt that changed no file, and announce it (CLAUDE.md §8a).

    The owner's diagnostics for OPEN-259 D2: `roles.coder.empty_attempts` in
    usage.json, and an `empty-attempt` NOTICE naming the task, the attempt
    (the ledger's own `task.attempts`, the number ledger.json shows), the
    gate it drew, and how many in a row -- so the second, which BLOCKS the
    task, says so. The NOTICE is written at once; the counter reaches
    usage.json at the next `flush_usage` (the next coder dispatch) or at the
    run's end.

    The gate's state is said because the two-empty note quotes the gate only
    when it is red: a green gate that judged no tests (OPEN-12/13's vacuous
    pass) and one that ran them both leave it out, and this tells them apart.

    Defensive like `_notice_context_overflow`: a stand-in context carries no
    sink, and bookkeeping may never end a run.
    """
    if context.usage is not None:
        context.usage.record_empty_attempt("coder")
    trace = getattr(context.subagents, "trace", None)
    if trace is None:
        return
    try:
        if not report.passed:
            state = "failing"
        elif tests_produced_no_judgement(report):
            state = "passed with no tests judged"
        else:
            state = "passed with tests run"
        text = (
            f"{task.id}: attempt {task.attempts} changed no file (gate {state}); "
            f"{in_a_row} in a row"
        )
        if in_a_row >= MAX_EMPTY_ATTEMPTS:
            text += f" -- {task.id} is BLOCKED"
        trace.notice(text, role="coder", name=EMPTY_ATTEMPT_NOTICE)
    except Exception:  # noqa: BLE001 -- bookkeeping may never end a run
        _LOG.debug("empty attempt not announced", exc_info=True)


def _note_fixes_still_failing(task: Task, report: Any, context: LoopContext) -> None:
    """Count a gate that still shows some of `task.fixes`, and announce it.

    The owner's diagnostics for OPEN-259 D1 (2026-12-30): usage.json's
    `run.fixes_still_failing` counts gates that still showed some of a
    task's `fixes`, and a `fixes-still-failing` NOTICE names the task and
    those failures. Called once per gate `run_task` records as the next
    task's baseline, after that gate's escalation check. A task with no
    `fixes` has nothing to count.

    Defensive like `_note_empty_attempt`: a stand-in context carries no sink,
    a stand-in report may carry no blocker, and bookkeeping may never end a
    run.
    """
    if not task.fixes:
        return
    try:
        still = sorted(failure_keys(report) & frozenset(task.fixes))
        if not still:
            return
        if context.usage is not None:
            context.usage.record_fixes_still_failing()
        trace = getattr(context.subagents, "trace", None)
        if trace is None:
            return
        listed = "".join(f"\n  {key}" for key in still)
        trace.notice(
            f"{task.id}: {len(still)} of the failure(s) it was added to fix still fail:{listed}",
            role="rudra",
            name=FIXES_STILL_FAILING_NOTICE,
        )
    except Exception:  # noqa: BLE001 -- bookkeeping may never end a run
        _LOG.debug("fixes still failing not announced", exc_info=True)


def _exhaustion_line(task: Task, answered: Any, last: Any, context: LoopContext) -> str:
    """The sentence under `N attempts exhausted`: was it converging? (OPEN-160)

    The owner's option B': the budget is not extended -- replayed, a
    converging attempt was followed by a passing one 0 times in 4 -- but a
    reader of an exhausted task should not have to reconstruct the answer
    from dispatch records, which is what `06-troubleshooting.md` told them
    to do. Records `task.convergence`, and emits a notice when there is a
    verdict. Empty when there is no pair of gates to compare.
    """
    read = convergence(answered, last) if last is not None else None
    if read is None:
        return ""
    verdict, reason = read
    task.convergence = verdict
    if verdict == CONVERGING:
        sentence = (
            f"The last attempt was converging: {reason}. A fresh run with a larger "
            "[agent] max_fix_attempts may finish it; --continue does not retry a "
            "BLOCKED task."
        )
    elif verdict == UNREADABLE:
        sentence = f"Whether the last attempt was converging cannot be read: {reason}."
    else:
        sentence = f"The last attempt was not converging: {reason}."
    trace = getattr(context.subagents, "trace", None)
    if trace is not None:
        try:
            trace.notice(f"{task.id}: {sentence}", role="rudra", name=FIX_BUDGET_NOTICE)
        except Exception:  # noqa: BLE001 -- observability never ends a run
            _LOG.debug("could not emit the fix-budget notice", exc_info=True)
    return sentence


def _refund_dependency_gate(task: Task, report: Any, context: LoopContext, spent: int) -> bool:
    """Give back the attempt a gate cost if its only failures were missing packages.

    OPEN-161, the owner's option A, triggered on the gate itself. The coder
    has no shell, so a package nobody declared surfaces only as a failed
    import at the gate, one per gate -- and every coder in the archive that
    was shown one declared it on its next attempt. What spent the budget was
    finding them: run `4989aefefacb`'s t1 met greenlet on its third and last
    gate and was BLOCKED without ever being shown it. The plan wanted the
    refund judged one attempt LATER, once the next attempt had edited a
    dependency file; after the exhausting gate there is no next attempt, so
    that rule could not rescue the one case it was filed on.

    OPEN-46's give-back, applied to a different event: `task.attempts -= 1`
    under the ceiling `run_task` already holds. Returns whether it did.
    """
    if spent >= MAX_DEPENDENCY_GATES:
        return False
    packages = missing_packages(report, local_module_names(context.project_path).__contains__)
    if not packages:
        return False
    named = ", ".join(packages)
    task.attempts -= 1
    task.dependency_gates = (*task.dependency_gates, named)
    if context.usage is not None:
        context.usage.record_dependency_gate()
    sentence = (
        f"{task.id}: the gate failed only on packages the project does not declare "
        f"({named}); that attempt is not charged ({spent + 1} of {MAX_DEPENDENCY_GATES})"
    )
    context.console.print(f"[dim]{escape(sentence)}[/dim]")
    trace = getattr(context.subagents, "trace", None)
    if trace is not None:
        try:
            trace.notice(sentence, role="rudra", name=DEPENDENCY_GATE_NOTICE)
        except Exception:  # noqa: BLE001 -- observability never ends a run
            _LOG.debug("could not emit the dependency-gate notice", exc_info=True)
    return True


UPGRADE_GUARD_NOTICE = "upgrade-guard"
UPGRADE_OVERRIDE_NOTICE = "upgrade-override"


def guard_task(task: Task, context: LoopContext) -> GuardDecision:
    """Whether the knowledge graph records this task's upgrade as harmful.

    Unblocked whenever there is nothing to consult: no graph, no detectable
    upgrade, no adverse edge. A fresh project must never be gated.
    """
    try:
        if context.kg is None:
            return evaluate_guard(None, [])
        intent = context.upgrade_intent
        if intent is None:
            return evaluate_guard(None, [])
        return evaluate_guard(intent, context.kg.adverse_upgrades(intent.package))
    except Exception:  # noqa: BLE001 -- the guard fails open; it never ends a run
        _LOG.debug("upgrade guard failed open", exc_info=True)
        return evaluate_guard(None, [])


_KNOWN_BAD_CHOICES = (
    ("decline", "Decline", "block this task", "d"),
    ("proceed", "Proceed", "run the upgrade anyway", "p"),
)


async def resolve_known_bad(decision: GuardDecision, context: LoopContext) -> bool:
    """Whether a task the guard blocked may run anyway.

    Unattended (`--auto`, or no terminal) the answer is the config flag, and
    it is False by default. Attended, the user is asked, and no answer --
    EOF, Ctrl-C, a closed pipe -- is a decline: an upgrade a run already
    failed must never be repeated because a prompt went unanswered.
    """
    from rudra.permissions import stdin_is_interactive

    cfg = context.cfg
    flag = bool(getattr(getattr(cfg, "tools", None), "proceed_known_bad", False))
    mode = getattr(getattr(cfg, "permissions", None), "mode", "ask")
    if mode == "auto" or not stdin_is_interactive():
        return flag

    from rudra.ui import Cancelled, Choice, Chosen, initial
    from rudra.ui.prompt import ask as ask_selection
    from rudra.ui.prompt import ask_off_loop

    console = context.console
    console.print(f"\n[bold yellow]{escape(decision.explanation())}[/bold yellow]")
    choices = tuple(
        Choice(value=v, label=label, description=desc, hotkey=key)
        for v, label, desc, key in _KNOWN_BAD_CHOICES
    )
    try:
        outcome = await ask_off_loop(
            lambda: ask_selection(initial(choices), console=console),
            name="rudra-known-bad",
        )
    except (EOFError, KeyboardInterrupt):
        return False
    if isinstance(outcome, Cancelled) or not isinstance(outcome, Chosen) or not outcome.values:
        return False
    return outcome.values[0] == "proceed"


def _guard_notice(context: LoopContext, text: str, name: str) -> None:
    trace = getattr(context.subagents, "trace", None)
    if trace is None:
        return
    try:
        trace.notice(text, role="rudra", name=name)
    except Exception:  # noqa: BLE001 -- observability never ends a run
        _LOG.debug("could not emit the %s notice", name, exc_info=True)


def _guard_summary(task: Task, decision: GuardDecision, *, verb: str) -> str:
    intent = decision.intent
    target = f"{intent.package} {intent.version or '(unversioned)'}" if intent else "?"
    runs = ", ".join(sorted({e.run_id for e in decision.evidence})) or "unknown"
    return f"{task.id}: upgrade of {target} {verb} a failed run (evidence run {runs})"


def _supersede_upgrade(context: LoopContext, task: Task, *, upgrade_proven: bool) -> None:
    """Record the overridden upgrade's success so the graph stops blocking it."""
    # Only a PROVEN upgrade heals the record: the gate genuinely passed (not an
    # inherited red) and a dependency manifest actually changed this run.
    if not upgrade_proven or context.kg is None or task.id not in context.overridden_upgrades:
        return
    try:
        intent = context.upgrade_intent
        if intent is None or not intent.version:
            return
        written = context.kg.record_successful_upgrade(
            intent.package, intent.version, when=datetime.now(timezone.utc).isoformat()
        )
        if written and context.usage is not None:
            context.usage.record_kg_edge("coder")
    except Exception:  # noqa: BLE001 -- bookkeeping never ends a run
        _LOG.debug("could not supersede the adverse edge", exc_info=True)


def _on_task_done(context: LoopContext, task: Task, *, verdict: Any) -> None:
    """Everything a DONE task writes to memory. The one copy both DONE writes
    call: `run_task`'s and `recheck_blocked`'s."""
    record_task_in_memory(context.paths, task)
    record_task_memory(context, task)
    proven = verdict is PASSED and dependency_manifest_touched(task.files_touched) is not None
    _supersede_upgrade(context, task, upgrade_proven=proven)


def _record_block_signal(task: Task, report: Any, context: LoopContext) -> None:
    """Store what the laya loop-recovery gate needs when a task goes BLOCKED.

    The gate's exception lines, MASKED exactly as C6.5a's signature is
    (`_exception_lines`), and the undeclared packages the gate named
    (`missing_packages`). Both are derived from the report that is live here and
    gone by the time the consult runs -- and, in the parallel path, computed in
    a worktree that is removed before the consult. Pure bookkeeping: never
    raises, and leaves the fields empty when there is nothing to classify.
    """
    try:
        blocker = getattr(report, "blocker", None)
        tail = getattr(blocker, "output_tail", "") if blocker is not None else ""
        task.block_gate_output = "\n".join(_exception_lines(tail)) if tail else ""
        try:
            is_local = local_module_names(context.project_path).__contains__
            # missing_packages is gated on blocker.outcome == FAILED, which
            # excludes a pytest COLLECTION ImportError (outcome ERROR) -- the
            # dominant missing-dependency shape. Fall back to reading the block's
            # own exception text so ADD_DEP_TASK can still name the package
            # (OPEN-177; both apply the same non-local/non-stdlib filter).
            task.block_packages = missing_packages(report, is_local) or missing_modules_in_text(
                task.block_gate_output, is_local
            )
        except Exception:  # noqa: BLE001 - a package parse must not end a run
            task.block_packages = ()
    except Exception:  # noqa: BLE001 - diagnostic capture may never fail a run
        task.block_gate_output = ""
        task.block_packages = ()


async def run_task(task: Task, ledger: Ledger, *, context: LoopContext) -> Outcome:
    """Write, verify, fix, reverify -- until the gate passes or we stop.

    DONE is written in two places. Here, after an attempt that changed a file,
    on a gate that passed or failed only on what was failing before the task
    began and is not among the failures it was added to fix (`task.fixes`,
    OPEN-259 D1). And in `recheck_blocked`, when a BLOCKED task's re-checked
    gate is judged the same way (OPEN-259 D3). laya's gate re-run, in
    `recover_or_consult`, calls it; so does `work()`, through
    `_recheck_unblocked`: once a recovery task is DONE, cascading up the
    `unblocks` chain, and once a task the stale-failures consult added is
    DONE, for every task still BLOCKED (OPEN-296), each at most once per
    call.
    """
    # The run's upgrade intent comes from the user's request, never from this
    # subtask's description, which the planner has rephrased. Fails open.
    try:
        context.upgrade_intent = detect_upgrade_intent(ledger.request or "", {})
    except Exception:  # noqa: BLE001 -- detection never ends a run
        _LOG.debug("upgrade intent detection failed open", exc_info=True)
        context.upgrade_intent = None
    tested = False
    blocker_text = ""
    # Gates this call gave back for failing only on undeclared packages
    # (OPEN-161). Per call, so per task per run, like the budget (OPEN-136).
    dependency_refunds = 0
    # Whether a gate has already declined this task in this call (OPEN-123):
    # an attempt that wrote and failed, or one that changed no file. It keeps
    # a retry off OPEN-142's tester route below. In memory, like `inherited`:
    # a fresh process has no evidence and says what it said before.
    rejected = False
    # How many served attempts in a row have changed no file (OPEN-259 D2),
    # and whether the last served one did. MAX_EMPTY_ATTEMPTS in a row BLOCK
    # the task. A given-back dispatch (the `result.error` branches) leaves
    # both as they are, since it is not an attempt (OPEN-46); an attempt that
    # changed a file resets both.
    empty_in_a_row = 0
    changed_nothing = False
    # The gate the NEXT attempt is sent, the one THIS attempt answers, and the
    # last gate a writing attempt drew -- the pair `_exhaustion_line` compares
    # (OPEN-160). A give-back re-sends the same gate, so `answered` holds.
    sent: Any = None
    answered: Any = None
    last_gate: Any = None
    # What was already failing before this task ran (OPEN-23). Captured ONCE,
    # here, and deliberately not refreshed per attempt: a regression attempt 1
    # introduced must still be this task's own on attempt 2, and re-reading
    # the baseline inside the loop would launder it into an inheritance.
    #
    # Minus the failures the task was added to fix (OPEN-259 D1; the owner,
    # 2026-12-30: "A task's inherited failures become 'what was failing when
    # it began, minus `fixes`'"). Those predate the task too, and are its own
    # job. A task with no `fixes` inherits the whole baseline, as before.
    # Recorded on the task before the upgrade guard and the window refusal
    # below, so a task BLOCKED there still says what it began with.
    task.start_failures = tuple(sorted(context.failure_baseline))
    inherited = frozenset(task.start_failures) - frozenset(task.fixes)
    # Across every attempt, not per attempt: "how long did this task take"
    # is the question, and a task that failed twice before passing cost
    # the user all three tries (C9.6).
    started = time.monotonic()

    def _stop(outcome: Outcome) -> Outcome:
        """Record the elapsed time, save, and return. Assignment BEFORE the
        save, or the ledger on disk reports 0.0 for a task that took a
        minute."""
        # Stored at full precision and rounded only where it is shown.
        # Rounding here made a task that finished in under 10 ms read as
        # 0.0 -- never true of real work, but it also meant the stored
        # number was a display decision rather than a measurement.
        task.seconds = time.monotonic() - started
        # A run that stops mid-task must leave that task PENDING, never
        # IN_PROGRESS: Ledger.resumable() excludes IN_PROGRESS on purpose
        # (ledger.py:91-100), so leaving it there makes `--continue` skip
        # the one task that never finished. This is A1.93 on the STOP_RUN
        # path -- the cancel handler below already does the same thing for
        # the same reason, and the two paths must not disagree.
        if outcome is Outcome.STOP_RUN and task.status is TaskStatus.IN_PROGRESS:
            task.status = TaskStatus.PENDING
        ledger.save(context.paths.ledger_json)
        return outcome

    def _empty_attempt(report: Any, reply: str) -> Outcome | None:
        """Judge a served attempt that changed no file (OPEN-259 D2).

        It is a failed attempt, never DONE. The MAX_EMPTY_ATTEMPTS-th in a
        row BLOCKS the task, in the order the same-failure-twice block below
        uses: the note, the laya recovery signal from this live report, the
        save, then the palace. Returns that Outcome, or None when the loop
        should go round again. One copy, for every place in this loop that
        finds an attempt changed no file. The caller has already run the
        escalation check, which comes first (OPEN-135).
        """
        nonlocal empty_in_a_row, changed_nothing, blocker_text, sent, rejected
        empty_in_a_row += 1
        _note_empty_attempt(task, context, report, in_a_row=empty_in_a_row)
        if empty_in_a_row >= MAX_EMPTY_ATTEMPTS:
            task.status = TaskStatus.BLOCKED
            task.note = _two_empty_note(reply, report, context.project_path)
            _record_block_signal(task, report, context)
            outcome = _stop(Outcome.BLOCKED)
            record_block_memory(context, task)
            return outcome
        task.note = _wrote_nothing_note(blocker_text, report, context.project_path)
        # Then the blocker moves on to THIS gate (OPEN-131). Only the writing
        # branch used to assign it, so a retry after an attempt that wrote
        # nothing was sent the last blocker an attempt that DID write drew, or
        # none: run a4196786280d's t2 retried with no failure text, and t9 was
        # told `No module named 'main'` two gates after that failure had gone.
        # After the note, which quotes what this attempt had been asked to
        # fix. A gate with no blocker that judged the tests leaves nothing to
        # fix, so the earlier failure is dropped (OPEN-275). A vacuous one (no
        # blocker, no test judgement) leaves both alone.
        if report.blocker is not None:
            blocker_text = _blocker_text(report, context.project_path) + _env_sync_note(context)
            sent = report
        elif not tests_produced_no_judgement(report):
            blocker_text = ""
            sent = report
        rejected = True
        changed_nothing = True
        ledger.save(context.paths.ledger_json)
        return None

    # Every coder invocation this task makes, served or not. `task.attempts`
    # counts only the ones that RAN (OPEN-46 §6 option C), so it can stay the
    # same across two dispatches -- and a thread id keyed on it alone would
    # then repeat, handing the second invocation whatever partial state the
    # first one left in the checkpointer. This counter never goes backwards.
    dispatch = 0
    # The snapshot a failed invocation's diff started from, carried to the
    # next dispatch (OPEN-130). An invocation that fails mid-stream has run:
    # t9's dispatch 2 in run a4196786280d edited tests/conftest.py and then
    # exhausted on 429. A fresh snapshot for the next dispatch put that edit in
    # no diff, so a served attempt that wrote nothing itself read as an empty
    # diff, and the gate never judged the edit as the task's work.
    carried: dict[str, str] | None = None
    # THIS RUN may serve max_fix_attempts attempts, whatever the task already
    # spent (OPEN-136). The bound used to read `task.attempts` alone, which
    # persists in the ledger, and `_stop` returns a STOP_RUN task to PENDING
    # with its attempts spent (A1.93, above) -- so `--continue` re-entered
    # here, found the condition already false, dispatched NOTHING, and fell to
    # the BLOCKED tail, whose keyword guard does not spare an escalation note:
    # a user who granted the shell and resumed was told `3 attempts exhausted`
    # instead of what the gate had refused.
    #
    # A ceiling and not a second counter, because OPEN-46's give-back
    # (`task.attempts -= 1` on an invocation the provider never served) has to
    # apply to whatever the loop is bounded by, and two counters that must
    # agree are how `_is_build_output` drifted into three spellings (OPEN-64).
    #
    # Pre-dispatch triage (OPEN-178 / S6): laya reads the task once before any
    # coder invocation. `extra_attempts` is a DELTA (0 unless confident-hard),
    # so the budget can only ever rise above the floor -- a wrong label never
    # starves a task. `skip_tests` gates the tester dispatch far below. An
    # unavailable or unwired engine yields Triage.safe() (tester runs, no
    # delta): today's path, the safe direction. The laya forward pass blocks,
    # so it runs off the event loop.
    engine = getattr(context, "decide", None)
    task_triage = (
        await asyncio.to_thread(triage, engine, task.description)
        if engine is not None and engine.available()
        else Triage.safe()
    )
    budget = task.attempts + context.cfg.agent.max_fix_attempts + task_triage.extra_attempts

    # The upgrade guard: BEFORE any coder invocation. A task whose upgrade
    # the knowledge graph records as having failed is refused here, not
    # discovered failing again. No new failure occurred, so no adverse edge
    # is written for it (record_block_memory is deliberately not called).
    decision = guard_task(task, context)
    if decision.blocked:
        _guard_notice(context, _guard_summary(task, decision, verb="matches"), UPGRADE_GUARD_NOTICE)
        if context.usage is not None:
            context.usage.record_upgrade_guard("coder")
        if not await resolve_known_bad(decision, context):
            task.status = TaskStatus.BLOCKED
            task.note = decision.explanation()
            return _stop(Outcome.BLOCKED)
        context.overridden_upgrades.add(task.id)
        if context.usage is not None:
            context.usage.record_upgrade_override("coder")
        _guard_notice(
            context,
            _guard_summary(task, decision, verb="proceeds despite"),
            UPGRADE_OVERRIDE_NOTICE,
        )

    while task.attempts < budget:
        dispatch += 1
        answered = sent
        task.attempts += 1
        task.status = TaskStatus.IN_PROGRESS
        ledger.save(context.paths.ledger_json)
        # Beside the ledger save, not instead of it (OPEN-88). These are the
        # two facts about a run in progress -- what is being worked, and what
        # it has cost so far -- and they are worth equally little if one of
        # them is two hours stale. Per ATTEMPT and not per task, because run
        # `fc543fb2b82f`'s worst task was a single 2,704 s attempt.
        flush_usage(context)

        # Two starting points, and they differ only after a failed dispatch.
        # `own` is THIS invocation's: what it changed is what its record may
        # claim. `before` reaches back to the first of a run of failed
        # dispatches, so the attempt's diff -- the empty-diff guard's input --
        # still holds their writes. Measured against `before` alone, t9's
        # dispatch 3, which only read, would be recorded as having changed
        # dispatch 2's tests/conftest.py.
        own = attempt_snapshot(context)
        before = own if carried is None else carried
        carried = None
        result = await run_subagent(
            "coder",
            _coder_prompt(
                task, blocker_text, changed_nothing=changed_nothing, show_fixes=not rejected
            ),
            context=context.subagents,
            thread_id=f"{context.subagents.session_id}-{task.id}-a{task.attempts}-{dispatch}",
        )
        _record_left_out(task, result.text)

        if result.error and result.context_overflow:
            # item 1b: a window refusal -- Rudra's own pre-send ceiling
            # (PromptTooLong) or the server's ContextTooLong -- is NOT the
            # generic run-error path. That path retries fresh up to
            # MAX_CONSECUTIVE_RUN_ERRORS (three full redos) and names no window;
            # a window refusal is deterministic about its cause, so it is
            # retried ONCE (a fresh invocation rebuilds with a small prompt) and
            # then this task is stopped cleanly as BLOCKED. The per-task counter
            # is separate from `run_errors` so one overflow does not spend the
            # run's generic error budget, and a served invocation resets it
            # below. The attempt is given back for the generic path's reason:
            # the coder's work never landed.
            task.context_overflows += 1
            _record_touched(task, changed_since(context, own))
            carried = before
            if context.usage is not None:
                context.usage.record_context_overflow("coder")
            _notice_context_overflow(context, result.error)
            if task.context_overflows >= MAX_CONTEXT_OVERFLOWS:
                task.note = _context_overflow_block_note(result.error)
                task.run_errors = (*task.run_errors, _context_overflow_sentence(result.error))
                task.status = TaskStatus.BLOCKED
                return _stop(Outcome.BLOCKED)
            task.run_errors = (*task.run_errors, _context_overflow_sentence(result.error))
            task.note = _context_overflow_sentence(result.error)
            task.attempts -= 1
            ledger.save(context.paths.ledger_json)
            continue

        if result.error:
            # The coder did not finish: a build failure, or an exception
            # mid-stream. `runner.py` reports both as `str(exc)` -- it catches
            # every Exception -- so a provider's HTTP 500 arrives here
            # indistinguishable from a missing package. Only the tool
            # histogram says whether the invocation got as far as a call, and
            # a mid-stream failure may have written files first (OPEN-130).
            #
            # This used to end the run outright, on the reasoning that both
            # are "environment-class and would recur on every remaining
            # task". A 500 is the counterexample, and it cost run
            # `eb2e1e2e2b2c` all eleven of its tasks 693 seconds in
            # (OPEN-33). So: spend the attempt, and stop only once the
            # errors have actually shown they recur.
            context.run_errors += 1
            # What it changed before failing is the task's work (OPEN-130):
            # recorded now, because the run may stop on this very error, and
            # carried, so the next served dispatch is judged on it. Its OWN
            # diff: an earlier failed dispatch's writes are already recorded.
            wrote = _record_touched(task, changed_since(context, own))
            carried = before
            # Durably first, then in `note` -- which does not survive this
            # task finishing (OPEN-46). One sentence, written once.
            task.note = _record_run_error(
                task, "coder", result.error, tools=result.tools, wrote=wrote
            )
            # Give the attempt back (OPEN-46 §6, option C, chosen by the owner
            # 2026-09-01). The retry budget is for a coder that produced a turn
            # and got it wrong; this one never ran, so the task has not had a
            # try and must not be charged for one. run14's t8 was lost exactly
            # here -- "after 4 attempt(s): NotFoundError (404). Nothing was
            # written." spent all three attempts on an endpoint that served no
            # call, and the task that would have done the work was never
            # attempted.
            #
            # This does NOT make the loop unbounded, and the bound is the one
            # already above: MAX_CONSECUTIVE_RUN_ERRORS ends the RUN after
            # three in a row, and any served invocation resets it. Uncharging
            # the attempt is why option C is small -- §6 sized it as "the
            # largest change" before §5 built the counter and the record it
            # needs.
            #
            # The decrement happens BEFORE the ceiling returns, so a task the
            # run stops on reports the tries it actually had.
            #
            # It used to say `--continue` therefore resumes such a task "with
            # its budget intact", which was true only of a stop on THIS branch
            # -- the only one that gives an attempt back. A stop after served
            # attempts, an escalating gate above all, left the budget spent and
            # the resume dispatched nothing (OPEN-136). The budget is this
            # run's now, so the claim holds on every path, and
            # `test_a_task_the_run_stopped_on_is_dispatched_again_on_resume`
            # is the test this comment lacked (OPEN-64's rule).
            task.attempts -= 1
            if context.run_errors >= MAX_CONSECUTIVE_RUN_ERRORS:
                return _stop(Outcome.STOP_RUN)
            ledger.save(context.paths.ledger_json)
            continue

        # A run that happened. Whatever else went wrong with it, the
        # provider is answering -- which is the only thing the counter above
        # is measuring.
        context.run_errors = 0
        # ...and it was not a window refusal, so the per-task overflow run ends
        # too (item 1b): the retry-once bound counts CONSECUTIVE overflows.
        task.context_overflows = 0

        if result.halted_reason:
            # A guard fired. Recorded for the summary; the gate below is what
            # says how badly the attempt actually went.
            task.note = result.halted_reason
            _record_halt(task, result, context)

        touched = _record_touched(task, changed_since(context, before))
        # One gate for both branches below. Each used to open with this same
        # call; choosing between them now needs its answer (OPEN-142).
        report = await _verify(task, context)
        # The task's OWN work, judged by no gate in this call, over a gate
        # that is green and ran no tests (OPEN-142). That is a task resumed
        # after a stop -- run E's t1, whose files E1 wrote before its gate
        # escalated -- whose coder, finding the work in place, correctly wrote
        # nothing. The empty-diff branch refuses a vacuous green (OPEN-12/13)
        # and blocked it for its own work, where the writing branch sends the
        # tester for the same files, so the attempt goes there. It is still an
        # empty attempt if the tester writes nothing either (OPEN-259 D2,
        # below). On this gate's answer, never on "files of its own" alone: `last_signature`
        # survives a stop and a resumed coder is sent no blocker, so over a
        # FAILING gate the writing branch would block the first resumed
        # attempt as no progress, having told it nothing -- the plan's first
        # condition did. `not rejected` keeps OPEN-123's retry where it was.
        own_work_untested = (
            bool(task.files_touched)
            and not rejected
            and report.passed
            and tests_produced_no_judgement(report)
        )
        # No `before is not None` qualifier any more: `attempt_snapshot`
        # always has one, and the qualifier was what disabled this guard
        # outside a git repository (OPEN-13). The ATTEMPT's diff, never
        # `task.files_touched`, which since OPEN-123 holds every attempt's.
        if not touched and not own_work_untested:
            # An attempt that changes no file is a failed attempt, whatever
            # the gate says and whatever earlier attempts wrote (OPEN-259 D2;
            # the owner, 2026-12-30: "Empty diff = failed attempt"). It is
            # never DONE from here. Two in a row BLOCK the task
            # (MAX_EMPTY_ATTEMPTS), so a coder that rightly writes nothing
            # again is not retried until the budget runs out. This reverts
            # OPEN-27, which marked an empty diff DONE over a green gate that
            # ran the tests, and OPEN-132, which did the same over a gate
            # already red when the task began. The gate still runs: its
            # failure is what the next attempt is sent (OPEN-131), and what
            # the two-empty note quotes.
            #
            # An escalation stops the run from this branch too (OPEN-135).
            # The check lived only on the path below, so a gate no model can
            # fix -- a denied command, a missing tool, an internal error --
            # sent a coder that had correctly written nothing back for another
            # try, and the task ended BLOCKED with every attempt spent; in
            # `ask` mode, a user who rejected the test command was asked again
            # on each one. Before any verdict is read, so nothing that reads
            # one can call a gate that did not run a pass.
            if report.escalate:
                task.note = _blocker_text(report, context.project_path)
                return _stop(Outcome.STOP_RUN)
            # What the NEXT task inherits, as on the writing path below. No
            # verdict is read here any more: nothing on this branch is DONE.
            context.failure_baseline = failure_keys(report)
            # This gate still shows whether the task's `fixes` are gone, so it
            # is counted too (OPEN-259 D1).
            _note_fixes_still_failing(task, report, context)
            stopped = _empty_attempt(report, result.text)
            if stopped is not None:
                return stopped
            continue

        # What the ATTEMPT changed: the coder's diff, and after a tester runs,
        # that diff read again. Coder and tester together are the attempt.
        changed = touched

        # An attempt that changed a file ends a run of empty ones (OPEN-259 D2).
        # The coder's diff is enough to ask: an attempt only the tester wrote in
        # comes by OPEN-142's route, which needs `not rejected`, and every empty
        # attempt sets `rejected`, so the count is already 0 there.
        if touched:
            empty_in_a_row = 0
            changed_nothing = False

        # The tester writes tests; it does not re-do the task. Re-verifying
        # in place rather than looping is deliberate: `continue` here would
        # send the *coder* round again and spend an attempt on work that
        # already passed.
        if (
            report.passed
            and not tested
            and not task_triage.skip_tests
            and tests_produced_no_judgement(report)
        ):
            tested = True
            tester_result = await run_subagent(
                "tester",
                _tester_prompt(task),
                context=context.subagents,
                thread_id=f"{context.subagents.session_id}-{task.id}-tester",
            )
            _record_halt(task, tester_result, context)
            if tester_result.error:
                # The tester's silence was worse than the coder's, and
                # OPEN-46 is where it surfaced: the coder's error branch
                # at least writes `note`, while this result went only to
                # `_record_halt` -- which returns early unless a guard
                # fired. So a tester whose model call exhausted the retry
                # budget was recorded in no field at all, and the task
                # went on to pass with the gate reporting no test
                # judgement.
                #
                # NOT into `note`, and not into `context.run_errors`: a
                # dead tester does not fail the task (the gate already
                # passed), `note` is read by a MODEL later (CR-C4), and
                # counting it toward MAX_CONSECUTIVE_RUN_ERRORS would end
                # runs over optional work.
                _record_run_error(task, "tester", tester_result.error, tools=tester_result.tools)
            elif tester_result.ok and _called_nothing(tester_result, TESTER_TOOL):
                # OPEN-98. The same silence one CONDITION over, and this is
                # the case the run was actually lost to: the tester wrote
                # its test file, said "Wait, I made an error. The file path
                # should be relative to the project root, not absolute. Let
                # me check the project structure." -- and the turn ended,
                # because that message carried no tool call. langgraph's
                # ReAct loop stops on an AIMessage with no tool calls, which
                # `_FINISH_RULES` deliberately teaches as the completion
                # signal (OPEN-42), and nothing distinguishes "I am done"
                # from "I have noticed a mistake and am about to fix it".
                #
                # `subagent_done` recorded `ok: true`, no halt, no error, so
                # `_record_halt` returned early and the branch above did not
                # apply: steps 3 and 4 of the tester's own workflow -- run
                # the suite, report what failed -- never happened, and the
                # invocation appeared in NO field of the ledger.
                #
                # A record and not a repair: it does not fix the stop
                # condition, it makes the next occurrence one grep away
                # instead of a reconstruction from 678 lines of JSONL
                # (CLAUDE.md 8a failure shape 4).
                _record_incomplete(task, "tester", f"calling {TESTER_TOOL}")
            changed = _record_touched(task, changed_since(context, before))
            report = await _verify(task, context)

        if report.escalate:
            task.note = _blocker_text(report, context.project_path)
            return _stop(Outcome.STOP_RUN)

        # Every gate run updates what the NEXT task inherits, including a
        # failing one -- that is the whole point. Set before the branches
        # below so no early return can skip it.
        verdict = verdict_for(report, inherited=inherited)
        context.failure_baseline = failure_keys(report)
        # Before the empty-attempt return below, so OPEN-142's route is
        # counted too. A gate whose verdict is PASSED or INHERITED shows none
        # of `fixes`, since `inherited` excludes them (OPEN-259 D1).
        _note_fixes_still_failing(task, report, context)

        # OPEN-142's route gets here with an empty coder diff. If no tester
        # changed a file either, the attempt is empty and no verdict applies
        # (OPEN-259 D2). After the escalation check above, as on the empty-diff
        # branch.
        if not changed:
            stopped = _empty_attempt(report, result.text)
            if stopped is not None:
                return stopped
            continue

        if verdict is PASSED or verdict is INHERITED:
            task.status = TaskStatus.DONE
            # An inherited failure is not this task's blocker, but it is not
            # nothing either: the note is the only place a reader learns the
            # suite was already red when this task started, and why it passed
            # anyway (OPEN-23).
            task.note = "" if verdict is PASSED else _inherited_note(report, inherited)
            outcome = _stop(Outcome.DONE)
            _on_task_done(context, task, verdict=verdict)
            return outcome

        signature = failure_signature(report)
        blocker_text = _blocker_text(report, context.project_path) + _env_sync_note(context)
        sent = last_gate = report
        if signature is not None and signature == task.last_signature:
            task.status = TaskStatus.BLOCKED
            # The blocker, not just the shape of the failure. `task.note` is
            # what consult_planner interpolates verbatim when it asks for a
            # different approach (planner_agent.py), and what
            # record_block_memory files in the palace -- so overwriting it
            # with a content-free string meant the planner was asked to
            # re-plan around a failure it was told nothing about, and the
            # palace stored a bug with no bug in it (CR-C4).
            task.note = f"no progress: the same failure twice\n\n{blocker_text}"
            _record_block_signal(task, report, context)
            outcome = _stop(Outcome.BLOCKED)
            record_block_memory(context, task)
            return outcome
        task.last_signature = signature
        rejected = True
        # After C6.5a, so a coder that did not declare the package draws the
        # same gate and is BLOCKED above rather than refunded (OPEN-161).
        if _refund_dependency_gate(task, report, context, dependency_refunds):
            dependency_refunds += 1

    task.status = TaskStatus.BLOCKED
    if not any(kept in task.note for kept in ("wrote nothing", "could not run", "stopped mid-run")):
        # Same reason as above (CR-C4): the count is not a blocker. "could
        # not run" is excluded for the same reason "wrote nothing" is -- it
        # names what actually happened, and "3 attempts exhausted" with an
        # empty blocker names nothing (OPEN-33).
        # The first line stays exactly `N attempts exhausted`: readers, the
        # troubleshooting page and the archive replays key on it.
        line = _exhaustion_line(task, answered, last_gate, context)
        head = f"{task.attempts} attempts exhausted" + (f"\n{line}" if line else "")
        task.note = f"{head}\n\n{blocker_text}".rstrip()
    _record_block_signal(task, last_gate, context)
    outcome = _stop(Outcome.BLOCKED)
    record_block_memory(context, task)
    return outcome


async def recheck_blocked(task: Task, context: LoopContext, *, trigger: str) -> bool:
    """Run a BLOCKED task's own gate once more; True when it is now DONE.

    OPEN-259 D3, and the owner's "One rule for both": the re-check after a
    recovery task and laya's RERUN_GATE judge the task here, against what it
    began with minus its `fixes`. `trigger` is the id of the task whose DONE
    triggered it (a recovery task, or the stale-failures consult's task,
    OPEN-296), or `LAYA_RERUN`.

    A gate that escalates leaves the task BLOCKED and does not stop the run
    (call 8). It also leaves the baseline alone: it did not judge the code, so
    its empty key set would read as "nothing is failing" (OPEN-291). Every
    other gate replaces the baseline, before any return, because
    `recover_or_consult` reads it after a failed re-check. A failed re-check
    leaves `note` as it was; `rechecks` and the NOTICE record it.

    Cascading up the `unblocks` chain (call 12), the stale-consult sweep
    (OPEN-296) and saving the ledger are left to the callers:
    `_recheck_unblocked` cascades, sweeps and saves after each re-check. On
    laya's route `recover_or_consult` saves a failed one before it
    consults, and `work()` saves as soon as `recover_or_consult` returns.
    """
    report = await _verify(task, context)
    left = sorted(failure_keys(report))
    if getattr(report, "escalate", False):
        # The baseline stays as it was: this gate judged nothing (OPEN-291).
        verdict = "escalated"
        entry = f"after {trigger}: escalated"
    else:
        context.failure_baseline = frozenset(left)
        inherited = frozenset(task.start_failures) - frozenset(task.fixes)
        verdict = verdict_for(report, inherited=inherited)
        if verdict == PASSED:
            entry = f"after {trigger}: passed"
        elif verdict == INHERITED:
            entry = f"after {trigger}: passed except for inherited: {', '.join(left)}"
        else:
            entry = f"after {trigger}: still failing"
            if left:
                entry += f": {', '.join(left)}"
    passed = verdict in (PASSED, INHERITED)
    task.rechecks = (*task.rechecks, entry)

    try:
        usage = getattr(context, "usage", None)
        if usage is not None:
            usage.record_recheck(passed)
        trace = getattr(getattr(context, "subagents", None), "trace", None)
        if trace is not None:
            listed = "".join(f"\n  {key}" for key in left)
            trace.notice(
                f"{task.id} re-checked after {trigger}: {verdict}{listed}",
                role="rudra",
                name=RECHECK_NOTICE,
            )
    except Exception:  # noqa: BLE001 -- bookkeeping may never end a run
        _LOG.debug("re-check not announced", exc_info=True)

    if not passed:
        return False

    older = ""
    if left:
        listed = "".join(f"\n  {key}" for key in left)
        older = f", except for {len(left)} failure(s) that were failing before it began:{listed}"
    if trigger == LAYA_RERUN:
        note = f"recovered: the gate passed on re-run (transient/environment failure){older}"
    else:
        # Read before the note is replaced.
        old = task.note.split("\n", 1)[0]
        ending = older or "."
        note = f"recovered by {trigger}: its own gate now passes{ending}"
        note += f"\n\nIt had been blocked: {old}"
    task.status = TaskStatus.DONE
    task.note = note
    _on_task_done(context, task, verdict=verdict)
    return True


async def _recheck_unblocked(done: Task, ledger: Ledger, context: LoopContext) -> None:
    """Re-check the BLOCKED tasks that `done` going DONE may have recovered.

    A task's targets are read when its turn comes. For a task with `unblocks`,
    a blocked consult's recovery task, the target is the task it names
    (OPEN-259 D3). For a task with `fixes` and no `unblocks`, it is every task
    still BLOCKED, in ledger order: the sweep (OPEN-296). In this module only
    `work()`'s stale-failures consult adds that shape, since it opens the one
    `ledger.fixing` outside `ledger.unblocking` (call 1); `load` reads both
    fields back, so a resumed task of that shape sweeps too. Any other task has
    no target.

    Each target that passes has gone DONE, so it is queued and its own targets
    are re-checked in turn (call 12), and a stale-consult task a re-check made
    DONE sweeps too (call 4). The queue is breadth first: a task that passes is
    walked on from only after the rest of the current task's targets, so one
    that passes in a sweep waits for the rest of that sweep, and the targets
    after it there name the sweep's task as their trigger. A task with
    `unblocks` walks only its own chain and never sweeps itself, though the
    blocked consult gave it `fixes` too (call 5). A target that
    fails is not walked on from: the `unblocks` walk, which has that one
    target, stops there; the sweep moves on to the next BLOCKED task (call 3).

    A target is skipped when it is no longer BLOCKED, or when this call has
    already re-checked it: no task has run since, so a second gate run would
    only repeat the first, and the owner's cost is one gate run per BLOCKED
    task. So each BLOCKED task is re-checked at most once per call.
    A sweep's targets are every task then BLOCKED, so a task the sweep made
    DONE, a recovery task or a stale-consult one, re-checks nothing more.

    The ledger is saved after each re-check (CLAUDE.md §8a shape 2). A
    `CancelledError` goes through to `work()`, which ends the run as a cancel
    (call 13): the task being re-checked is left as it was, since
    `recheck_blocked` awaits its gate before changing anything, and what an
    earlier re-check wrote is already saved.
    """
    judged: set[str] = set()
    queue = [done]
    while queue:
        current = queue.pop(0)
        if current.unblocks:
            targets = [ledger.get(current.unblocks)]
        elif current.fixes:  # added by the stale-failures consult (OPEN-296)
            targets = [t for t in ledger.tasks if t.status is TaskStatus.BLOCKED]
        else:
            targets = []
        for blocked in targets:
            if blocked is None or blocked.status is not TaskStatus.BLOCKED:
                continue
            if blocked.id in judged:  # one gate run per BLOCKED task (owner)
                continue
            judged.add(blocked.id)
            passed = await recheck_blocked(blocked, context, trigger=current.id)
            ledger.save(context.paths.ledger_json)
            if passed:
                queue.append(blocked)


async def recover_or_consult(
    task: Task,
    ledger: Ledger,
    request: str,
    *,
    context: LoopContext,
    planner: Any,
    can_rerun: bool,
) -> None:
    """Take a laya deterministic recovery for a BLOCKED task, or re-consult.

    The one path both block-consult sites use (work() and run_parallel_work).
    When the laya decision layer is confident about the failure's cause and a
    safe deterministic recovery applies, take it and SKIP the planner re-consult
    (a Vaayu round-trip, OPEN-177). Otherwise -- unavailable, abstain, a class
    with no safe recovery, a flaky class where the gate cannot be re-run here, a
    missing-dependency block with no parsed package, or a block with no gate
    output -- re-consult ``breakdown`` exactly as today.

    ``can_rerun`` is True only where the blocked task's code is in the working
    tree (serial ``work()``); the parallel path's worktree is removed before the
    consult, so RERUN_GATE there degrades to a re-consult.

    RERUN_GATE goes through `recheck_blocked`, which judges the gate against
    what the blocked task began with (``start_failures - fixes``), not by a
    fully green one (OPEN-259 D3, the owner's "One rule for both").

    Mutates the ledger/task. Everything it adds is worked NEXT, inside the one
    ``ledger.unblocking(task.id)`` window the planner path already used
    (OPEN-158), so the recovery task carries ``unblocks`` and is inserted ahead
    of the first pending task. The laya call runs off the event loop
    (``asyncio.to_thread``) because the forward pass blocks.
    """
    engine = getattr(context, "decide", None)
    with ledger.unblocking(task.id):
        action = None
        if engine is not None and engine.available() and task.block_gate_output:
            action = await asyncio.to_thread(
                recovery_route,
                engine,
                task.block_gate_output,
                packages=task.block_packages,
            )
        if action is RecoveryAction.RERUN_GATE and can_rerun:
            if await recheck_blocked(task, context, trigger=LAYA_RERUN):
                return
            # The failed re-check's `rechecks` line goes to disk before the
            # consult, which a Ctrl-C or kill may never return from (OPEN-294,
            # CLAUDE.md §8a shape 2).
            ledger_json = getattr(getattr(context, "paths", None), "ledger_json", None)
            if ledger_json is not None:
                try:
                    ledger.save(ledger_json)
                except Exception:  # noqa: BLE001 -- bookkeeping may never end a run
                    _LOG.debug("failed re-check not saved", exc_info=True)
            # Still failing (or escalated): re-running again will not help, so
            # re-consult below.
        # OPEN-259 D1 (2026-12-31): whatever is added here answers for everything
        # failing now that the blocked task did not inherit. Inherited is what
        # was failing when it began, minus its `fixes`, so a blocked recovery
        # task hands on what it was added to fix and left red (OPEN-287). Read
        # after the re-run above, which replaces the baseline unless its gate
        # escalated (OPEN-291). Its own `if` rather than an `elif` only so this
        # can sit between them: the two actions exclude each other.
        baseline = getattr(context, "failure_baseline", frozenset())
        inherited = frozenset(task.start_failures) - frozenset(task.fixes)
        own = frozenset(baseline) - inherited
        with ledger.fixing(own):
            if action is RecoveryAction.ADD_DEP_TASK and task.block_packages:
                names = ", ".join(task.block_packages)
                ledger.add(
                    f"The gate for task {task.id} failed only because these packages are "
                    f"not installed: {names}. Declare them in the project's dependency "
                    f"manifest (pyproject.toml dependencies, or requirements.txt) so the "
                    f"gate can import them. Do not change the blocked task's code; only add "
                    f"the dependency declaration."
                )
                return
            await planner(ledger, request, stage="breakdown", reason="blocked", task=task)


_STATUS_MARK = {
    TaskStatus.DONE: "[green]✓[/green]",
    TaskStatus.BLOCKED: "[red]✗[/red]",
    TaskStatus.DROPPED: "[yellow]–[/yellow]",
    TaskStatus.PENDING: "[dim]·[/dim]",
    TaskStatus.IN_PROGRESS: "[dim]·[/dim]",
}

_NOT_ATTEMPTED = "never attempted — the run stopped"
_UNFINISHED = (TaskStatus.PENDING, TaskStatus.IN_PROGRESS)


def _was_started(task: Task) -> bool:
    """Did anything happen to this task, whatever its status says?

    A task the run stops on is PENDING again on purpose (A1.93, `_stop`), so
    status cannot answer (OPEN-133). `run_errors` counts because OPEN-46 gives
    a failed invocation's attempt back: `attempts` can be 0 for a task a coder
    was dispatched on.
    """
    return bool(task.attempts or task.run_errors or task.halts or task.files_touched)


def _unfinished_note(task: Task) -> str:
    """What the summary says of a PENDING task (OPEN-133).

    Run a4196786280d ended "t9 … (926.9s) never attempted — the run stopped"
    for a task with 2 attempts, a halt and five run errors, and the sentence
    replaced the note saying why. A started task keeps its note.
    """
    if not _was_started(task):
        return _NOT_ATTEMPTED
    line = f"not finished — the run stopped after {task.attempts} attempt(s)"
    return f"{line}\n{task.note}" if task.note else line


def _review_prompt(ledger: Ledger) -> str:
    """Tell the reviewer what this run touched, by name (A1.68).

    `git_diff` shows changes to *tracked* files, and on a greenfield run
    every file is new and untracked, so the reviewer was handed nothing
    and reported nothing -- silently, because an empty review prints
    nothing. It worked exactly when a file was already committed, which is
    the case Rudra is least often pointed at.

    The names come from the ledger rather than from a second git call: the
    loop already recorded them per task, and since A1.66 that record is
    file-level and correct. Blocked tasks are included deliberately --
    half-finished work is what most deserves a second opinion.

    **What this says about `git_diff` is a statement about the TOOL, and it
    took OPEN-152 to make it a true one.** A1.68 shipped two halves the same
    day, and the other one -- `tools/git_tools.py::_untracked_note` -- made a
    broad `git_diff` NAME untracked files rather than answer "No changes in
    the working tree". This sentence went on denying that for a year: it said
    `git_diff` "will show nothing" on a new project, which stopped being true
    the moment its sibling shipped, and was never true of a file the run
    EDITED rather than created. Measured on run G2 (`eed59b91daca`): the
    reviewer read it and called `ls` plus seven `read_file`s, no `git_diff`,
    in a repository where `main.py` and `.rudra/AGENTS.md` were both tracked
    and modified -- so it re-read whole files instead of reading the two-line
    change, and OPEN-147's guard got no occasion to be verified on.

    Still no git call here: which files are tracked is a question this
    function deliberately does not ask (A1.68 chose the ledger over a second
    git call), and it does not need to -- what each tool SHOWS is a fixed
    fact, so the reviewer can be told both and pick. `tests/test_loop_engine.py`
    pins the claim against `_untracked_note` itself, so the two cannot drift
    apart again silently, which is what they did the first time.
    """
    seen: dict[str, None] = {}
    for task in ledger.tasks:
        for path in task.files_touched:
            seen.setdefault(path, None)

    prompt = "Review the changes this run made and report any problems."
    if seen:
        listed = "\n".join(f"- {path}" for path in seen)
        prompt += (
            f"\n\nThese files were written or changed:\n{listed}\n\n"
            "git_diff is the shorter read for a file that existed before this "
            "run: it shows what changed rather than the whole file. For a file "
            "this run created, git does not track it yet, so git_diff lists it "
            "as untracked without a diff and read_file is what shows you its "
            "contents."
        )
    return prompt


async def review_once(context: LoopContext, ledger: Ledger) -> None:
    """One advisory pass over everything that changed. Printed, never acted on.

    D9's split: the deterministic gate decides done-or-not; the reviewer
    comments on quality and gates nothing.
    """
    result = await run_subagent(
        "reviewer",
        _review_prompt(ledger),
        context=context.subagents,
        thread_id=f"{context.subagents.session_id}-review",
    )
    if result.text.strip():
        context.console.print("\n[bold]Review[/bold] [dim](advisory)[/dim]")
        # OPEN-217: model-written, so escaped. Printed as markup, `[/usr/bin]`
        # raised MarkupError after every task was done, and `dict[str, int]`
        # printed as `dict`.
        context.console.print(escape(result.text))

    # A guard fired, or the reviewer never produced a turn. Say so (OPEN-35).
    # `run_subagent` returns text="" when a guard fires before any prose, and
    # printing only `.text` meant run 36023bb8bdd1 said NOTHING about a
    # reviewer killed mid-read -- which read as a crash. The coder path has
    # recorded this since 9c (`result.halted_reason` -> task.note); this is
    # the same report, on the one path that had none. Still advisory: it
    # gates nothing and changes no exit code.
    #
    # OPEN-227: a last reply cut off at the output cap ends the invocation
    # normally, so it carries neither reason, and replay rv-new1-ia-ultra
    # saved 21,117 characters cut mid-sentence as a finished review.
    reason = result.halted_reason or result.error
    if not reason and result.truncated:
        reason = (
            "the reviewer's last reply hit its output cap and was cut off "
            "([model.reviewer] max_output_tokens)"
        )
    if reason:
        context.console.print(f"\n[dim]Review incomplete: {escape(reason)}[/dim]")
    _write_review(context, result.text, reason)


REVIEW_GLOB = "review-*.md"


def _write_review(context: LoopContext, text: str, reason: str | None) -> Path | None:
    """Save the review where the archive will find it (OPEN-216, design §5.4).

    Named per run for the reason `debug-<id>.jsonl` is: a fixed `review.md`
    would still hold the previous run's review whenever a run never reaches
    this stage, and the archive would file it under the new run. Redacted
    because the folder this lands in is the one a user emails (§8a).
    Bookkeeping, so every failure is swallowed and the run carries on.
    """
    paths = getattr(context, "paths", None)
    if paths is None:
        return None
    body = text.strip()
    if reason:
        body = f"{body}\n\nReview incomplete: {reason}".strip()
    if not body:
        return None
    logs = Path(paths.logs)
    path = logs / f"review-{context.subagents.session_id}.md"
    try:
        path.write_text(redact(body) + "\n", encoding="utf-8")
    except OSError:
        return None
    prune_debug_logs(logs, pattern=REVIEW_GLOB)
    return path


_ARCHITECTURE_PROMPT = """You are updating a project's engineering memory.

Below is the running log of work completed on this project, and the current
Architecture Notes. Rewrite the Architecture Notes so they describe how this
project is built: its layout, its boundaries, and any decision a future
contributor would otherwise have to rediscover.

Write prose, not a changelog. Do not list the tasks back. Do not invent
anything the log does not support. Reply with the notes and nothing else.

## Current Architecture Notes
{notes}

## Session Log
{log}
"""


def record_task_in_memory(paths: Any, task: Task) -> None:
    """Append one completed task to AGENTS.md's Session Log (C7.3).

    Deterministic: the description is the task's own, and `files_touched`
    came from git rather than from the model (S9c). Nothing here may raise
    -- a task that genuinely finished must not be undone by a memory write.

    Absent AGENTS.md is a no-op, not a create: `_ensure_agents_md` owns
    creating it, and inventing one here would produce a memory file for a
    project that never ran a plan.
    """
    from rudra.context.agents_md import append_session_entry, format_entry, write_agents_md

    try:
        path = paths.agents_md
        if not path.is_file():
            return
        entry = format_entry(
            datetime.now(timezone.utc).date().isoformat(),
            task.id,
            task.description,
            tuple(task.files_touched),
        )
        # Atomic: AGENTS.md is durable and is the project's whole
        # cross-session memory, and the `except OSError` below cannot
        # restore a half-written one (CR-A5).
        write_agents_md(path, append_session_entry(path.read_text(encoding="utf-8"), entry))
    except OSError:
        return


def record_task_memory(context: Any, task: Task) -> None:
    """File one completed task in the palace (C8.3).

    The palace twin of record_task_in_memory, and deliberately adjacent to
    it: AGENTS.md is the recent window, capped at 20 (S12.4), and the
    palace is the unbounded history. Writing both from the same place is
    what makes C8.9's "must not diverge" structural rather than a promise.

    No try/except here on purpose -- MemoryStore.write is already
    @degrades-wrapped, and a second guard would swallow a Rudra bug as if
    it were a ChromaDB one.
    """
    store = getattr(context, "memory", None)
    if store is None:
        return
    files = ", ".join(task.files_touched) if task.files_touched else "no files changed"
    store.write(
        MemoryEntry(
            content=fit_content(f"Completed: {task.description}. Files: {files}."),
            room="tasks",
            added_by="rudra",
        )
    )


def record_block_memory(context: Any, task: Task) -> None:
    """File one blocked task and its blocker (C8.3).

    Bug-to-fix pairs are what make this worth storing: the next run's
    planner sees what stopped the last one before it plans the same thing
    again.

    `fit_content`, because the note quotes a test tail capped at the same
    8000 characters as a memory, plus a prefix -- run `4989aefefacb` ended
    on the difference (OPEN-153). Only the palace's copy is cut; the note
    itself stays verbatim for the ledger and the planner.
    """
    from rudra.loop.dependencies import dependency_manifest_touched

    store = getattr(context, "memory", None)
    if store is not None:
        store.write(
            MemoryEntry(
                content=fit_content(
                    f"Blocked: {task.description}. Reason: {task.note or 'unknown'}."
                ),
                room="blockers",
                added_by="rudra",
            )
        )

    # The structured twin of the prose above: a blocked task that changed a
    # dependency manifest AND names a concrete version is an upgrade that
    # went bad. Facts are not plumbed to this call site, so intent is read
    # from the run's request, cached on the context by `run_task`.
    kg = getattr(context, "kg", None)
    if kg is None or dependency_manifest_touched(task.files_touched) is None:
        return
    intent = getattr(context, "upgrade_intent", None)
    if intent is None or intent.version is None:
        return
    kg.record_adverse_upgrade(
        intent.package,
        intent.version,
        run_id=context.subagents.session_id,
        reason=(task.note or "").split("\n")[0],
        when=datetime.now(timezone.utc).isoformat(),
    )


def record_plan_memory(store: Any, facts: Any, tasks: Any) -> None:
    """File the approved plan's facts, each with its source (C8.3).

    Facts, not the task list: the tasks are this run's shape and mean
    nothing to the next request, which is why the ledger is volatile
    (D15). A fact carries why it is believed, and that survives.
    """
    if store is None or facts is None:
        return
    for key, fact in facts.items():
        store.write(
            MemoryEntry(
                content=f"{key} = {fact.value} ({fact.source}: {fact.why})",
                room="decisions",
                added_by="rudra",
            )
        )


SUMMARISER_ROLE = "summariser"
"""The summariser's name in every record it leaves: its `retry` notice, its
telemetry span and its `model_call` records (OPEN-127). Not a `usage.json`
role, and must not become one -- that file keeps four (OPEN-58)."""


async def summarise_architecture(context: LoopContext, ledger: Ledger) -> None:
    """Fold the run's Session Log into Architecture Notes. One model call.

    Runs once, at run end, and only when something reached DONE. Wrapped
    so any failure costs polish rather than the run: the deterministic
    entries are already on disk, which is why the Python half is done
    first.

    `context._model` is a test seam -- when absent the model comes from
    build_model("default"). Documented rather than hidden, because an
    undocumented seam is a trap for the next reader.
    """
    from rudra.context.agents_md import replace_section, section_body, write_agents_md

    if not any(task.status is TaskStatus.DONE for task in ledger.tasks):
        return

    try:
        path = context.paths.agents_md
        if not path.is_file():
            return

        text = path.read_text(encoding="utf-8")
        model = getattr(context, "_model", None)
        if model is None:
            from rudra.llm import build_model

            # OPEN-167: this is the one build_model call outside a graph/probe,
            # so it must carry the run's session_id itself. Without it a
            # provider that requires one (Vaayu: REQUIRE_SESSION_ID) answers
            # 400 "names no session" and Architecture Notes silently never
            # fold. factory.py gates it on accepts_session_id, so a provider
            # that ignores session_id is unaffected. Same source as every
            # thread id in this file (context.subagents.session_id).
            session_id = getattr(getattr(context, "subagents", None), "session_id", None)
            model = build_model("default", context.cfg, session_id=session_id)

        # The one model call in this file that does not go through a
        # subagent or a planner stage, so it is the one that needs the
        # callbacks handed to it (OPEN-110). Without this the AGENTS.md
        # summariser is the single model call missing from a run's trace,
        # which is exactly the kind of "everything except" that makes a
        # trace untrustworthy.
        #
        # OPEN-192: and, for the same reason, the one call that needs its
        # STREAMING handed to it. `_should_stream`
        # (langchain_core/language_models/chat_models.py:537-573) has a final
        # affirmative branch that streams an `.invoke` when a streaming
        # callback handler is attached to the ambient run manager -- which
        # every in-graph call inherits from `agent.astream(...)`. This call is
        # in no graph, so it inherits none, and a plain `.ainvoke` goes out
        # wire-silent for its whole duration: non-streaming by construction,
        # heartbeats cannot help it, and a long generation looks exactly like a
        # hang (it is the run's LAST call, so "it hung at the end"). So when
        # `[agent] stream_out_of_graph` is on we consume the model's own stream
        # and fold it back into one message, bounding the call by the
        # inter-chunk timeout (OPEN-183) instead of a single read window. Read
        # defensively: a stand-in context has no `cfg.agent`, and the safe
        # fallback is the long-tested blocking path those doubles implement.
        telemetry = getattr(getattr(context, "subagents", None), "telemetry", None)
        stream_out_of_graph = bool(
            getattr(
                getattr(getattr(context, "cfg", None), "agent", None), "stream_out_of_graph", False
            )
        )
        prompt = [
            {
                "role": "user",
                "content": _ARCHITECTURE_PROMPT.format(
                    notes=section_body(text, "Architecture Notes"),
                    log=section_body(text, "Session Log"),
                ),
            }
        ]

        # `config=` only when there is something to put in it: an argument
        # that is always passed is an argument every caller's model must
        # accept, and the models here are sometimes doubles. `astream_to_message`
        # honours the same None-means-do-not-pass rule, so both branches share
        # one `cb`.
        def call(request: Any) -> Any:
            cb = telemetry.config(SUMMARISER_ROLE) if telemetry is not None else None
            if stream_out_of_graph:
                from rudra.llm.stream import astream_to_message

                return astream_to_message(model, request, config=cb)
            if cb is not None:
                return model.ainvoke(request, config=cb)
            return model.ainvoke(request)

        # Outside any agent graph, so no ModelRetryMiddleware wraps this
        # call -- and since OPEN-115 switched every client SDK's own retries
        # off, it would otherwise have none. The middleware's method is
        # called directly so the policy, the backoff and the `retry` notice
        # are the ones every other model call gets. `usage` is deliberately
        # not passed: this call is not in `usage.json`'s `calls`, and a
        # retry count with no call count is a rate with no denominator.
        from rudra.middleware.model_retry import ModelRetryMiddleware

        # One `model_call` record per attempt (OPEN-127). `usage` stays
        # unpassed for the reason above, and that had cost the record too:
        # only UsageMiddleware wrote one, and this call is in no graph. Step
        # 15's run made 131 chat/completions requests against 130 records, and
        # the missing one was this call -- the last a run makes, so the one a
        # user reporting "it hung at the end" most needs timed. A failure is
        # recorded and re-raised unchanged: the retry middleware decides.
        # OPEN-187: the prompt record, per attempt, wired here for the exact
        # reason `cached_tokens` was (OPEN-186 above) -- this call is in no
        # graph, so no UsageMiddleware emits it, and leaving it out reproduces
        # OPEN-127's "everything except" gap: the run's LAST model call, the
        # one a "it hung at the end" report most needs, would be the one with
        # no record of what was sent. The summariser sends no system message,
        # so the head is empty and the user prompt is the tail. Gated on the
        # same switch (`[agent] prompt_log`), read defensively because the model
        # here is sometimes a test double with a stand-in cfg.
        prompt_log = getattr(getattr(context, "cfg", None), "agent", None)
        prompt_log = getattr(prompt_log, "prompt_log", True)
        last_prompt_digest: str | None = None

        async def timed(request: Any) -> Any:
            nonlocal last_prompt_digest
            if prompt_log:
                last_prompt_digest = log_prompt(
                    SUMMARISER_ROLE,
                    "",
                    request if isinstance(request, list) else [],
                    previous_digest=last_prompt_digest,
                )
            started = time.perf_counter()
            try:
                answer = await call(request)
            except BaseException as exc:
                log_model_call(
                    SUMMARISER_ROLE,
                    time.perf_counter() - started,
                    ok=False,
                    error=type(exc).__name__,
                    exc=exc,
                )
                raise
            metadata = getattr(answer, "usage_metadata", None) or {}
            log_model_call(
                SUMMARISER_ROLE,
                time.perf_counter() - started,
                input_tokens=metadata.get("input_tokens"),
                output_tokens=metadata.get("output_tokens"),
                # The one call outside every graph needs the cache read wired
                # separately, or it reproduces OPEN-127's gap in miniature
                # (OPEN-186). Same single-source read as UsageMiddleware.
                cached_tokens=cache_read_from(metadata),
            )
            return answer

        retry = ModelRetryMiddleware(
            SUMMARISER_ROLE, trace=getattr(getattr(context, "subagents", None), "trace", None)
        )
        reply = await retry.awrap_model_call(prompt, timed)
        notes = str(getattr(reply, "content", "")).strip()
        if notes:
            write_agents_md(path, replace_section(text, "Architecture Notes", notes))
    except Exception:  # noqa: BLE001 - memory is polish; a run must survive it
        context.console.print("[dim]Could not update AGENTS.md architecture notes.[/dim]")


def write_usage_log(path: Path, usage: Any) -> None:
    """Write the run's tally beside permissions.jsonl and verify.log.

    Volatile subtree (D15): regenerated every run, never worth committing.
    Nothing here may raise. A run that finished its work must not be
    reported as failed because its own bookkeeping could not be written --
    the same rule _maybe_auto_branch follows for a branch it cannot make.

    Written even when no role made a call (OPEN-79). The `not usage.roles()`
    guard this used to carry predates OPEN-53's `run` block, and since that
    block exists an empty-roles run still has a true wall clock and a
    `suspended_seconds` -- which is exactly the number that settles "why did
    this take so long" for a run that died before it called anything.
    """
    if usage is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(usage.as_log(), indent=2), encoding="utf-8")
    except OSError:
        return


def flush_usage(context: Any) -> None:
    """Write the tally out mid-run, wherever the ledger is being saved.

    OPEN-88: `usage.json` reached disk in exactly two places, `work()`'s
    last statement and `RudraAgent.close()`, and both are ENDS. So the file
    that carries `seconds`, `calls`, `retries` and the true wall clock
    existed for every run except the ones anybody complains about -- because
    a run somebody is complaining about is one that has not finished. Run
    `fc543fb2b82f` was two hours into a single-page task with no
    `usage.json` in its logs directory at all.

    Cheap enough to do often: `write_usage_log` overwrites with one
    `write_text` of a few hundred bytes and swallows `OSError` itself. Read
    defensively for the reason `_write_usage_log` is -- several tests build
    a LoopContext with no usage and no paths.
    """
    usage = getattr(context, "usage", None)
    paths = getattr(context, "paths", None)
    if usage is None or paths is None:
        return
    logs = getattr(paths, "logs", None)
    if logs is None:
        return
    write_usage_log(Path(logs) / "usage.json", usage)


def notice_if_suspended(trace: Any, usage: Any) -> None:
    """Say once, at run end, that the machine slept through part of it.

    Every clock Rudra keeps counts only time the process was running, so a
    suspended machine leaves them all honest and all disagreeing with the
    user's stopwatch. run10 was 4888 seconds of wall clock over 1243
    seconds of counted time, and three sessions read the difference as a
    missing instrument before `pmset -g log` put macOS Deep Idle sleep in
    exactly the three gaps (OPEN-53).

    A NOTICE rather than a print, on OPEN-44's and OPEN-45's precedent: it
    is something that happened TO the run rather than something a model
    did, so it renders at VERBOSE and reaches the debug log at every
    level. `role="rudra"` for the reason the palace uses that name -- it
    marks what Rudra observed itself, as against what an agent said.

    Nothing here may raise, the rule `write_usage_log` follows: a run that
    finished its work must not be reported failed over its own
    bookkeeping (C7.5).
    """
    if trace is None or usage is None:
        return
    try:
        suspended = usage.suspended_seconds(wall_now=time.time(), mono_now=time.monotonic())
        if suspended < SUSPENDED_NOTICE_SECONDS:
            return
        wall = time.time() - usage.started_wall
        trace.notice(
            f"the machine was suspended for {suspended:.1f}s of this run's "
            f"{wall:.1f}s wall clock; every reported duration excludes it",
            role="rudra",
            name="suspended",
        )
    except Exception:  # noqa: BLE001 -- observability never ends a run
        return


def summarise(ledger: Ledger, console: Console, usage: Any = None, cancelled: bool = False) -> Any:
    """Print every task and return the run's result.

    A1.25 died here: there is no filter between what was declared and what
    is reported, and a task that was never attempted says so rather than
    vanishing.
    """
    # Local import: main_agent imports run_loop from this module, so a
    # module-level import would be a cycle. Same pattern build_backend
    # already uses for its backends.
    from rudra.agent.main_agent import AgentResult

    counts = ledger.counts()
    headline = (
        f"Tasks: {counts['requested']} requested · {counts['done']} done · "
        f"{counts['blocked']} blocked · {counts['dropped']} dropped"
    )
    if counts["pending"]:
        pending = [task for task in ledger.tasks if task.status in _UNFINISHED]
        started = sum(1 for task in pending if _was_started(task))
        if started:
            headline += f" · {started} unfinished"
        if len(pending) - started:
            headline += f" · {len(pending) - started} never attempted"
    if cancelled:
        headline = f"Cancelled — {headline}"
    console.print(f"\n[bold]{headline}[/bold]\n")
    if cancelled:
        # Said here rather than at the signal, because this is where the
        # user learns how much was left: the ledger a cancel leaves is the
        # ledger --continue already knows how to work.
        console.print("[yellow]Stopped by you. Resume with:[/yellow] rudra --continue\n")

    block = render_usage(usage)
    if block:
        console.print(block)
        console.print()

    # A1.89: `degrades` keeps a run alive through a broken palace, and this
    # is the other half of C8.6 -- a mandatory subsystem that quietly did
    # nothing is worse than one that failed. Printed after the tasks are
    # counted and before they are listed, because it explains an empty
    # `rudra memory list` the user is about to be surprised by.
    failure = last_failure()
    if failure:
        console.print("[yellow]Long-term memory failed this run — nothing was recorded.[/yellow]")
        console.print(f"[dim]{failure}[/dim]\n")

    for task in ledger.tasks:
        note = task.note
        if task.status in _UNFINISHED:
            note = _unfinished_note(task)
        # escape(): a task description is model-written and a bracketed
        # word in it would be parsed as a style tag (A1.91's class).
        took = f"  [dim]({task.seconds:.1f}s)[/dim]" if task.seconds >= 0.05 else ""
        console.print(f"  {_STATUS_MARK[task.status]} {task.id}  {escape(task.description)}{took}")
        if note:
            console.print(f"      [dim]{escape(str(note))}[/dim]")
        # OPEN-216: the coder's own account of what it chose not to build, from
        # its last invocation on this task. Model-written, so escaped.
        if task.left_out and not says_nothing(task.left_out[-1]):
            console.print(f"      [dim]Left out: {escape(task.left_out[-1])}[/dim]")

    files: list[str] = []
    for task in ledger.tasks:
        files.extend(task.files_touched)

    success = (
        counts["requested"] > 0
        and counts["done"] > 0
        and not (counts["blocked"] or counts["pending"])
    )
    return AgentResult(
        success=success,
        message=headline,
        files_created=sorted(set(files)),
        files_modified=[],
        iterations=sum(1 for task in ledger.tasks if task.attempts > 0),
        usage=usage,
    )


PREVIOUS_LEDGER = "ledger.previous.json"
"""Where a replaced ledger's unfinished work is kept (OPEN-74).

Beside `ledger.json`, in the same volatile `run/` subtree: it is a copy of
volatile state and has exactly its lifetime. ONE file, replaced each time
-- the recovery this supports is "the run I just lost", never an archive.
The archive is `state/archive.py`'s job and already keeps twenty.
"""


def preserve_previous_ledger(path: Path) -> int:
    """Copy a ledger with unfinished work aside. Returns what was at risk.

    `plan()` saves an empty ledger before its first model call, so the next
    request typed into the REPL replaces the previous run's tasks BEFORE
    the new plan exists. In the run this was filed on, fifteen pending
    tasks became `{"request": "yes", "tasks": []}` five minutes later --
    and both `cli.py`'s cancel message and `_provider_failure_message` had
    already promised `rudra --continue` would pick them up. Both were true
    when printed and false one line of input later.

    Gated on `Ledger.resumable()`, which is PENDING-only (A1.93), for the
    same reason `_provider_failure_message` is: a ledger of DONE and
    BLOCKED tasks resumes to nothing, so copying it aside would be noise
    rather than recovery.

    The bytes are copied verbatim rather than re-serialised from a parsed
    Ledger: what a user restores must be what the previous run wrote, not
    this version's idea of it. Nothing here raises -- bookkeeping must not
    end a run (write_usage_log's rule), and a ledger this cannot read is
    one the new run is about to replace anyway.
    """
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError:
        return 0
    try:
        pending = len(Ledger.load(path).resumable())
    except Exception:  # noqa: BLE001 - any unreadable ledger is not recovery
        return 0
    if not pending:
        return 0
    try:
        path.with_name(PREVIOUS_LEDGER).write_bytes(raw)
    except OSError:
        return 0
    return pending


async def plan(
    request: str,
    *,
    context: LoopContext,
    planner: Any,
    ledger: Ledger | None = None,
) -> Ledger:
    """Run the three planning stages and return the ledger they filled.

    Touches nothing in the project: no coder runs here, which is what
    makes `--plan` honest and what lets RudraAgent put an approval gate
    between this and work() (C6.9).

    `ledger` must be the SAME object the planner's tools were bound to --
    otherwise the tasks it adds are invisible. Defaults to a fresh one
    only so tests can drive planning without wiring an agent.
    """
    ledger = ledger if ledger is not None else Ledger()

    # BEFORE the save below, which is what destroys the previous run's
    # tasks (OPEN-74). Deleting resumable work is allowed -- one run, one
    # ledger -- but doing it silently, and before a new plan exists to
    # replace it, is not.
    replaced = preserve_previous_ledger(context.paths.ledger_json)
    if replaced:
        plural = "" if replaced == 1 else "s"
        context.console.print(
            f"[yellow]{replaced} unfinished task{plural} from the previous run "
            f"were replaced.[/yellow] "
            f"[dim]A copy is at .rudra/run/{PREVIOUS_LEDGER} — "
            f"restore it over ledger.json and use `rudra --continue`.[/dim]"
        )
        trace = getattr(getattr(context, "subagents", None), "trace", None)
        if trace is not None:
            trace.notice(
                f"replaced a ledger holding {replaced} unfinished task{plural}",
                role="planner",
                name="ledger",
            )

    # The one save that knows the request, so record it here (C7.2).
    # Every later save passes nothing and keeps it. Without this the field
    # existed and was always "", which a live run found and no unit test
    # could -- they called save(request=...) directly.
    ledger.save(context.paths.ledger_json, request=request)
    # The planner is not free -- run `fc543fb2b82f` spent 450 s across 18
    # calls here before the first task was dispatched, and a run examined
    # during planning had no tally at all (OPEN-88).
    flush_usage(context)

    # Three stages, in order (C6.7, S10b.1): settle the facts, decide the
    # shape, then declare the work. Each is a separate agent with its own
    # tools, so a stage cannot do another stage's job. Only `breakdown` is
    # ever re-entered, and only by work() below (S10b.3).
    #
    # Bare `await`, and that is a DECIDED disposition rather than a missing
    # handler (OPEN-83, owner's call 2026-09-02). A provider error to the
    # planner ends the run, where the identical error to the coder is
    # absorbed and the attempt refunded (run_task above). The asymmetry was
    # measured -- run `689f0ea263be` lost 26 queued tasks to one 500 -- and
    # kept: the planner is not optional the way a tester is, a run whose
    # breakdown cannot answer has no work to do, and `--continue` resumes
    # from the ledger, which is saved before this line and after every task.
    # So the cost is time, never output. Option B (count it into
    # `context.run_errors` at the re-consult sites and carry on) is written
    # up in full at docs/superpowers/plans/2026-09-02-open-83-planner-
    # provider-error-is-fatal.md §5(b); do not implement it without asking
    # again, and do not re-file the asymmetry as a defect.
    # OPEN-176: let laya decide whether clarify can be skipped (removes its
    # Vaayu round-trip). The predict() is a blocking forward pass, so offload
    # it; skip_clarify returns False on every uncertain/unavailable path, so a
    # None engine or any doubt runs all three stages exactly as before.
    skip = False
    engine = getattr(context, "decide", None)
    if engine is not None:
        skip = await asyncio.to_thread(
            skip_clarify,
            engine,
            request,
            greenfield=is_greenfield(context.project_path),
            interactive=getattr(context, "interactive", False),
            max_questions=context.cfg.agent.max_questions,
        )
        if skip:
            trace = getattr(getattr(context, "subagents", None), "trace", None)
            if trace is not None:
                trace.notice(
                    "clarify skipped: laya judged the request unambiguous",
                    role="planner",
                    name="clarify-gate",
                )

    for stage in ("clarify", "architect", "breakdown"):
        if stage == "clarify" and skip:
            continue
        await planner(ledger, request, stage=stage, reason="initial")

    return ledger


# How many times a run may block a task and ask the planner to try
# something else before giving up. Small on purpose: each cycle costs
# max_fix_attempts coder invocations plus a planner call, and a planner that
# has not found a working approach in this many tries is not going to
# (CR-C7).
MAX_BLOCKED_CONSULTS = 5


def _stale_failure_list(keys: frozenset[str]) -> str:
    """The unowned failures, one per line, sorted (OPEN-23).

    Sorted rather than in whatever order a set iterates: this text reaches a
    model AND a ledger a human reads, and two runs of the same red suite
    should produce the same lines in the same order.
    """
    return "\n".join(f"  {key}" for key in sorted(keys))


def effective_fanout(context: LoopContext) -> int:
    """How many tasks this run may work concurrently (Vaayu fan-out, Task 9).

    `1` whenever there is no limiter -- the serial path, byte-identical to
    before. Otherwise the endpoint's own `recommended_client_concurrency`
    (`limiter.limit_for` of the CODER role's resolved base_url, since the
    coder is the agent that fans out), clamped by `[tools] max_parallel_tasks`:
    `0` honors the server exactly, and a positive value can only LOWER the
    fan-out (`min`), never raise it above the server's number. Never below 1.
    """
    if context.limiter is None:
        return 1
    cap = context.limiter.limit_for(effective_base_url(context.cfg.model_for("coder")))
    mpt = context.cfg.tools.max_parallel_tasks
    return cap if mpt == 0 else max(1, min(cap, mpt))


def _should_parallelize(context: LoopContext) -> bool:
    """May work() fan out this run across worktrees? (Task 9)

    Every clause is a reason the serial path is correct and the parallel one
    is not yet safe, so all must hold:

    * `effective_fanout > 1` -- the endpoint said a client may batch and the
      user did not clamp it to 1;
    * the project is a clean git repository -- worktrees need `.git`, and
      fanning out over the user's uncommitted work would entangle it with the
      batch's merges (is_clean already excludes Rudra's own `.rudra/`);
    * the three factories are wired. `create_main_agent` always wires them
      (agent/main_agent.py, Task 9b), so on a real run this clause holds and
      the first two decide; a LoopContext built without them (tests, a
      caller that has none) stays serial.

    Cheap checks first (no git call at fanout 1 or when unwired).
    """
    if effective_fanout(context) <= 1:
        return False
    if context.reroot is None or context.make_worktree is None or context.run_main_gate is None:
        return False
    gate = context.subagents.gate
    if not is_repo(context.project_path, gate=gate, console=context.console, cfg=context.cfg):
        return False
    return is_clean(context.project_path, gate=gate, console=context.console, cfg=context.cfg)


async def work(
    request: str,
    *,
    context: LoopContext,
    planner: Any,
    ledger: Ledger,
) -> Any:
    """Run every pending task to a verdict, review once, and report.

    Consults only the `breakdown` stage, and only on a stall: the facts
    and the architecture were settled by plan(), and a user may since
    have approved them.

    Every `await planner(...)` below is unguarded on purpose, including the
    three re-consults that have a ledger to fall back on: a provider error
    here ends the run and `--continue` picks the pending tasks up. See
    plan() for why, and OPEN-83 for what the alternative would cost.

    A recovery task that ends DONE re-checks the BLOCKED task it unblocks,
    and on up the `unblocks` chain while each re-check passes (OPEN-259 D3,
    call 12). A task the stale-failures consult added that ends DONE
    re-checks every task still BLOCKED, in ledger order (OPEN-296). Both
    happen after `run_task` returns DONE, and after laya's re-run makes a
    blocked task DONE in `recover_or_consult`, in one `_recheck_unblocked`
    call, which re-checks each BLOCKED task at most once. An escalating
    re-check leaves its task BLOCKED and the run goes on (call 8).
    A Ctrl-C during one of these re-checks changes no task and ends the run
    as a cancel here (call 13). One during laya's own re-run is not caught
    here: it reaches the CLI, which ends the run as a cancel, and the task is
    unchanged because `recheck_blocked` awaits the gate before changing
    anything. The parallel loop re-checks nothing (loop/parallel.py).
    """
    # The one fork (Task 9a). When the endpoint allows a batch, the project
    # is a clean repo, and the worktree factories are wired (Task 9b), the
    # whole pending-loop is driven by the optimistic parallel driver instead.
    # Lazy import to break the engine<->parallel cycle (parallel imports this
    # module at its top). Everything below is the serial body, UNCHANGED.
    if _should_parallelize(context):
        from rudra.loop.parallel import run_parallel_work

        return await run_parallel_work(request, context=context, planner=planner, ledger=ledger)

    # Before any agent that holds a shell runs (OPEN-120) -- and not in
    # plan(), whose promise is that `--plan` writes nothing into the project.
    # No planner stage holds `execute`, so nothing is lost by waiting.
    await _sync_project_env(context)
    consulted_on_empty = False
    consulted_on_stale = False
    blocked_consults = 0
    cancelled = False

    while True:
        task = ledger.next_pending()
        if task is None:
            # Asked BEFORE "is anything missing?", and that order is the
            # point (OPEN-23). A red suite with an empty ledger is not a
            # question about the plan -- the plan may be complete and the
            # suite still failing on tests no task ever owned. A planner
            # reading a finished plan answers "nothing missing" and the run
            # ends, which is how a red suite used to leave no trace.
            #
            # Here rather than after the loop so a task it adds is actually
            # worked: `continue` re-enters with the new task pending.
            if context.failure_baseline and not consulted_on_stale:
                consulted_on_stale = True
                # OPEN-259 D1 (2026-12-31): a task added here was asked to fix
                # these, so predating it does not make them inherited.
                with ledger.fixing(context.failure_baseline):
                    await planner(
                        ledger,
                        request,
                        stage="breakdown",
                        reason="stale_failures",
                        feedback=_stale_failure_list(context.failure_baseline),
                    )
                continue
            if consulted_on_empty:
                break
            consulted_on_empty = True
            if ledger.ever_held_a_task():
                await planner(ledger, request, stage="breakdown", reason="ledger_empty")
            else:
                # OPEN-189. The breakdown stage declared NO task -- a failed
                # plan, not a finished one. Do NOT assert "every task is
                # finished" and do NOT offer the DONE sentinel (the sentinel is
                # what killed session ae00fb793f2d); tell the planner the truth
                # and that the subagents hold tools this stage does not,
                # including MCP, so a step it cannot take here it can still
                # plan for them. `consulted_on_empty` is the SAME one-shot
                # guard, so a second empty answer still breaks above and this
                # cannot loop.
                #
                # The planner's own last prose would be the fourth clause, but
                # consult_planner discards its return by a decided disposition
                # (OPEN-100) and the trace sink does not retain it, so sourcing
                # it would widen a contract the plan says not to reverse. Send
                # no feedback -- consult_planner defaults it to empty, which is
                # the "prose unavailable" fallback, and it keeps this call
                # symmetric with its ledger_empty sibling; the MCP-ownership
                # fact, the one thing the measured planner provably lacked,
                # still reaches it via NEVER_PLANNED_RECOVERY.
                await planner(ledger, request, stage="breakdown", reason="never_planned")
                # The run must say it happened, in a field no later branch
                # overwrites (CLAUDE.md §8a shape 4) and in a NOTICE. Persist
                # it: the task-is-None arm does not otherwise save, and a
                # record that never reaches ledger.json is not a record.
                sentence = (
                    "the breakdown stage planned no tasks; re-consulted once "
                    "(planner prose was not captured)"
                )
                ledger.run_errors = (*ledger.run_errors, sentence)
                ledger.save(context.paths.ledger_json)
                trace = getattr(getattr(context, "subagents", None), "trace", None)
                if trace is not None:
                    trace.notice(sentence, role="rudra", name=NEVER_PLANNED_NOTICE)
            continue

        try:
            outcome = await run_task(task, ledger, context=context)
        except asyncio.CancelledError:
            # A cooperative stop, not a teardown. The task goes back to
            # PENDING because Ledger.resumable() excludes IN_PROGRESS on
            # purpose (ledger.py:91-100) -- leaving it there is A1.93,
            # where `--continue` silently skips the one task the user
            # actually interrupted.
            if task.status is TaskStatus.IN_PROGRESS:
                task.status = TaskStatus.PENDING
            task.note = "cancelled by the user"
            ledger.save(context.paths.ledger_json)
            cancelled = True
            break
        ledger.save(context.paths.ledger_json)

        if outcome is Outcome.DONE:
            # OPEN-259 D3: a recovery task that passes re-checks the task it
            # unblocks; OPEN-296: a task the stale-failures consult added
            # re-checks every task still BLOCKED. Outside the `try` above, so
            # a Ctrl-C here writes "cancelled by the user" over no task
            # (call 13).
            try:
                await _recheck_unblocked(task, ledger, context)
            except asyncio.CancelledError:
                cancelled = True
                break
        if outcome is Outcome.STOP_RUN:
            context.console.print(
                f"\n[bold red]Run stopped early.[/bold red] [dim]{task.note}[/dim]"
            )
            break
        if outcome is Outcome.BLOCKED:
            # Only a stall consults the planner -- never an ordinary success.
            blocked_consults += 1
            if blocked_consults > MAX_BLOCKED_CONSULTS:
                # Bounded. `consulted_on_empty` was the only loop bound and
                # every block reset it, so a planner that answered each
                # "take a DIFFERENT approach" with add_tasks produced a task
                # that blocked, which consulted it again, indefinitely --
                # max_fix_attempts coder calls plus a planner call per
                # cycle, with Ctrl-C as the user's only exit (CR-C7).
                context.console.print(
                    f"\n[bold red]Stopping.[/bold red] [dim]{blocked_consults - 1} tasks "
                    f"blocked and re-planning is not making progress.[/dim]"
                )
                break
            consulted_on_empty = False
            # A laya deterministic recovery may skip the planner re-consult here
            # (OPEN-177); otherwise this re-consults exactly as before. What it
            # adds is worked next (OPEN-158). can_rerun=True: serial work()
            # leaves the blocked task's code in the working tree.
            await recover_or_consult(
                task, ledger, request, context=context, planner=planner, can_rerun=True
            )
            # laya's re-run appends to `rechecks` in there. A passing one is on
            # disk now, not at the next save (CLAUDE.md §8a shape 2); a failed
            # one was saved in there too, before its consult (OPEN-294).
            ledger.save(context.paths.ledger_json)
            if task.status is TaskStatus.DONE:
                # laya's re-run made it DONE, which makes it a recovery task
                # that passes too (call 12), when it has `unblocks`; or a task
                # the stale-failures consult added that went DONE, when it has
                # `fixes` and no `unblocks`, so it re-checks every task still
                # BLOCKED (OPEN-296).
                try:
                    await _recheck_unblocked(task, ledger, context)
                except asyncio.CancelledError:
                    cancelled = True
                    break

    run_usage = getattr(context, "usage", None)

    # Both of these are model calls, and somebody who just pressed Ctrl-C
    # is not waiting through two more inferences to be told they succeeded
    # in stopping. The usage log is still written: a cancelled run still
    # cost tokens and wall clock, which is exactly when that is worth
    # knowing.
    if not cancelled:
        if any(task.status is TaskStatus.DONE for task in ledger.tasks):
            await review_once(context, ledger)
        await summarise_architecture(context, ledger)

    notice_if_suspended(getattr(context.subagents, "trace", None), run_usage)
    write_usage_log(context.paths.logs / "usage.json", run_usage)
    return summarise(ledger, context.console, run_usage, cancelled=cancelled)


async def run_loop(
    request: str,
    *,
    context: LoopContext,
    planner: Any,
    ledger: Ledger | None = None,
) -> Any:
    """Plan, work, verify, and stop. The whole run.

    Kept as the composition of plan() and work() rather than replaced by
    them: it is what every 9c and 10b test drives, and a caller with no
    interest in the seam should not have to know one exists. The seam is
    used by RudraAgent, which puts the approval gate between the two
    (C6.9).

    `planner` is an awaitable called as
    `planner(ledger, request, stage=..., reason=..., task=...)`; it adds
    or drops tasks and records facts through its tools and returns
    nothing. Injected rather than constructed here so the loop is
    testable without a model.

    `ledger` must be the SAME object the planner's tools were bound to --
    otherwise the tasks it adds are invisible here. Defaults to a fresh
    one only so tests can drive the loop without wiring an agent.
    """
    filled = await plan(request, context=context, planner=planner, ledger=ledger)
    return await work(request, context=context, planner=planner, ledger=filled)


__all__ = [
    "LoopContext",
    "Outcome",
    "PREVIOUS_LEDGER",
    "SUMMARISER_ROLE",
    "attempt_snapshot",
    "changed_since",
    "effective_fanout",
    "flush_usage",
    "git_snapshot",
    "tree_snapshot",
    "plan",
    "preserve_previous_ledger",
    "review_once",
    "run_loop",
    "run_task",
    "record_task_in_memory",
    "record_task_memory",
    "record_block_memory",
    "record_plan_memory",
    "summarise",
    "summarise_architecture",
    "notice_if_suspended",
    "write_usage_log",
    "work",
]
