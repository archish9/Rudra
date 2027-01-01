"""What the run is trying to do, and how far it got.

Supersedes the bare-filename checklist in .rudra/run/PLAN.md (C6.10). That
file was prose the orchestrator parsed, which is why a plan item could be
silently dropped between what was requested and what was reported (A1.25).
Here the agent writes through typed tools and Rudra reads a structured
record, so the two are no longer the same artefact.

Pure data plus one file. Imports nothing from Rudra, so its tests need no
model, no backend and no gate.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path


class TaskStatus(StrEnum):
    """Where one task got to.

    DONE and BLOCKED are written by loop/engine.py and by nothing else --
    no agent-facing tool can produce them, which is how D9's "no LLM judge
    decides termination" is enforced structurally rather than by asking.
    """

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    BLOCKED = "blocked"
    DROPPED = "dropped"


@dataclass
class Task:
    """One unit of work the agent declared.

    A task is work, not a filename (spec S9c.2): "write tests for the
    parser" has no filename until it is done. `files_touched` records what
    it produced, across EVERY attempt (OPEN-123) -- it only ever grows --
    which is exactly the changed-file list 9a's syntax stage and stub scan
    need.
    """

    id: str
    description: str
    status: TaskStatus = TaskStatus.PENDING
    attempts: int = 0
    files_touched: tuple[str, ...] = ()
    last_signature: str | None = None
    note: str = ""
    # Every guard halt this task's subagents hit, in the order they
    # happened (OPEN-44). Beside `note` rather than in it, because the two
    # have different readers: `note` is interpolated verbatim into
    # consult_planner's prompt and filed in the palace by
    # record_block_memory (CR-C4), so a model reads it, while this is a
    # record of what RUDRA did -- and, critically, every branch that
    # rewrites `note` used to erase the halt with it, including the
    # passing one, which is the case a reader most needs it in.
    halts: tuple[str, ...] = ()
    # Every subagent invocation on this task that never ran at all, in the
    # order they happened (OPEN-46). Beside `halts` rather than in it,
    # because they are different events: a halt is an invocation Rudra
    # STOPPED, and this is one the provider never started -- a build
    # failure, or a retry budget that ran out.
    #
    # A list for exactly the reason `halts` is one. `note` was the only
    # place this landed and every branch that finishes a task rewrites it,
    # the passing one clearing it outright -- so run14's exhausted retry
    # budget, which cost task t8 outright, left nothing on disk anybody
    # could count afterwards. That is OPEN-44's failure one field over.
    run_errors: tuple[str, ...] = ()
    # Every gate whose only failures were packages nobody declared, one entry
    # per gate naming them, in order (OPEN-161). Each gave its attempt back,
    # so `attempts` alone no longer says how many gates the task drew; this
    # is the rest of that count, and a list for `halts`' reason.
    dependency_gates: tuple[str, ...] = ()
    # What each coder invocation on this task said it deliberately did not
    # build: the value of its reply's first `Left out:` line, in order (OPEN-216,
    # design §5.3). Append-only for `halts`' reason (§8a shape 4). Its reader is
    # the end-of-run summary, never a model, so it is not folded into `note`.
    left_out: tuple[str, ...] = ()
    # Whether the attempt that ran the fix budget out was converging, as
    # loop/bounds.py::convergence reads it: "converging", "not converging",
    # "unreadable", or "" when the task did not end that way (OPEN-160). A
    # field beside the note, whose second line says the same, because a note
    # is rewritten by every branch that finishes a task (CLAUDE.md 8a shape 4).
    convergence: str = ""
    # How many times in a row an invocation on this task failed with a context
    # overflow -- the local pre-send ceiling (PromptTooLong) or the server's
    # ContextTooLong (item 1b). The first retries fresh; the second stops the
    # task cleanly as BLOCKED. Reset by any invocation that did NOT overflow, so
    # this counts a run of window refusals, not a lifetime total. A plain int
    # like `attempts`; a fresh process (--continue) starts it at 0, the
    # retry-once-again direction.
    context_overflows: int = 0
    # The blocked task whose consult added this one, or "" (OPEN-158). Such a
    # task is queued NEXT rather than last, so ledger.json's order is no
    # longer the order tasks were declared in; this field is what says why.
    unblocks: str = ""
    # The failures this task was added to fix, as sorted `file:line` keys, or
    # () for any other task (OPEN-259 D1, owner 2026-12-30). It exists so that
    # such a task can be held to those failures by name. `add` sets it inside
    # `Ledger.fixing`. Saved in ledger.json and read back by `load`, so
    # --continue keeps it.
    fixes: tuple[str, ...] = ()
    # The failure keys already failing when this task started, sorted
    # (OPEN-259 D1, owner 2026-12-30). It exists to tell, beside `fixes`, what
    # the task began with from what it broke. Saved in ledger.json and read
    # back by `load`. `run_task` replaces it at entry, so a task --continue
    # works again records the new process's baseline; only a task it does not
    # work again keeps the old value.
    start_failures: tuple[str, ...] = ()
    # One line per re-check of this task while BLOCKED, naming what triggered
    # it and the result (OPEN-259 D3, owner 2026-12-30). Append-only for
    # `halts`' reason (CLAUDE.md §8a shape 4): a failed re-check leaves `note`
    # as it was, so this is where it is kept. Saved in ledger.json and read
    # back by `load`.
    rechecks: tuple[str, ...] = ()
    # Wall clock this task consumed, in seconds (C9.6, Step 15a). Recorded
    # by loop/engine.py at every exit from run_task, including the failing
    # ones: a task that burned three attempts is the one a user most wants
    # the number for. `save` uses asdict, so nothing there needed changing.
    seconds: float = 0.0
    # Every reason the parallel driver (loop/parallel.py) sent this task back
    # to PENDING to redo, in order: a merge conflict with a sibling, a merge
    # that was not ok, an integration-gate regression, or a worktree whose
    # work could not be committed. Beside `note` and append-only for `halts`'
    # reason (CLAUDE.md §8a shape 4): `run_task` OVERWRITES `note` on the
    # redo, so the only reason the prior attempt was discarded would vanish
    # exactly when the task later succeeded. Empty in a serial run.
    redo_reasons: tuple[str, ...] = ()
    # The last worktree id/path this task ran in before a redo, or "" in a
    # serial run. Diagnostic: it names where the discarded attempt happened,
    # so a reader of `redo_reasons` can find the lost work (CLAUDE.md §8a).
    worktree: str = ""
    # The signal the laya loop-recovery gate (OPEN-177) reads when this task is
    # BLOCKED: the gate's exception lines, MASKED exactly as C6.5a's signature
    # is (`loop/bounds.py::_exception_lines`), and the undeclared packages the
    # gate named (`loop/dependencies.py::missing_packages`). Set at the moment a
    # task goes BLOCKED; "" / () when the block produced no gate output (e.g. the
    # parallel redo cap), which the gate reads as "nothing to classify". Written
    # to ledger.json (masked, so strictly less sensitive than `note` beside it);
    # transient -- a resume never re-consults a BLOCKED task.
    block_gate_output: str = ""
    block_packages: tuple[str, ...] = ()


@dataclass
class Ledger:
    """Every task this run declared, in the order they will be worked.

    Declaration order, except that a blocked consult's tasks are inserted
    ahead of the pending ones (OPEN-158, `Task.unblocks`).
    """

    tasks: list[Task] = field(default_factory=list)
    # The request this plan was built for (C7.2). Resume compares against
    # it: working an old plan against a new intent is worse than refusing.
    request: str = ""
    # When it was last written, ISO-8601. Shown in the resume summary so a
    # user can tell a ledger from this morning from one from last week.
    saved_at: str = ""
    # Run-level failures that no task can carry (OPEN-189). Task.run_errors is
    # the per-task version, but the failure that matters most here -- a run
    # whose `breakdown` stage declared NO task -- has no task at all, so this
    # is its home. Append-only, for CLAUDE.md §8a failure shape 4: a record
    # must not be a single field that a later branch overwrites. Serialised to
    # ledger.json, which state/archive.py copies out, so the reader's checklist
    # finds it even after the project is gone.
    run_errors: tuple[str, ...] = ()
    # Has the over-decomposition guard already refused a list this run
    # (OPEN-90)? Deliberately NOT persisted -- `save` builds its payload
    # field by field, so this stays out of ledger.json -- because it is a
    # property of one run's conversation with the planner, not of the plan.
    #
    # It lives here rather than in create_ledger_tools' closure because
    # `breakdown` is re-entered on a block or an empty ledger and each
    # re-consult builds a fresh agent, so a closure flag would reset and
    # the guard could refuse for ever. A guard that refuses for ever turns
    # a bad plan into a run with no plan at all, which is worse than the
    # plan it refused.
    decomposition_refused: bool = False
    # Set only inside `unblocking`, and never persisted, for
    # `decomposition_refused`'s reason: it describes one consult, not the
    # plan. `_front_at` is where the consult's next task goes.
    _unblocking: str = field(default="", repr=False)
    _front_at: int | None = field(default=None, repr=False)
    # Set only inside `fixing`, and never persisted, for `_unblocking`'s
    # reason: it describes one consult. Each task keeps its own copy in
    # `Task.fixes`, which is persisted.
    _fixing: tuple[str, ...] = field(default=(), repr=False)
    # Has this ledger ever held a task, whatever its status and whether it
    # was later dropped (OPEN-189)? A monotonic flag, NOT len(self.tasks) > 0,
    # because the two questions differ: a run that planned and then retracted
    # is a different conversation to have with the planner than a run whose
    # `breakdown` stage declared nothing at all. The task-is-None arm of
    # loop/engine.py reads this to choose between the `ledger_empty` re-consult
    # ("every task is finished") and the `never_planned` one ("nothing was
    # declared"). Set by `add`, serialised by `save`, restored defensively by
    # `load` -- a pre-flag ledger.json carries no key and reads as
    # len(tasks) > 0, the honest inference for a file written before the flag,
    # which `--continue` must still read.
    _ever_held: bool = field(default=False, repr=False)

    def add(self, description: str) -> Task:
        """Add a task and return it -- appended, or next if unblocking.

        Ids are `t1`, `t2`, ... -- short enough to quote in a prompt and
        stable for the run's lifetime. An id is the count plus one whatever
        the position, and the list only grows, so an inserted task cannot
        reuse one.

        Inside `unblocking` the task goes ahead of every pending task, after
        any this same consult already added (OPEN-158). A blocked consult
        asks for a task that fixes the cause of the block; appended, it was
        worked after every task that cause could block -- run 19cde7ef0661
        hit MAX_BLOCKED_CONSULTS with its fix still queued, and run
        4989aefefacb's t18 was 17th in line.
        """
        self._ever_held = True
        task = Task(id=f"t{len(self.tasks) + 1}", description=description, fixes=self._fixing)
        if not self._unblocking:
            self.tasks.append(task)
            return task
        if self._front_at is None:
            self._front_at = next(
                (
                    index
                    for index, queued in enumerate(self.tasks)
                    if queued.status is TaskStatus.PENDING
                ),
                len(self.tasks),
            )
        task.unblocks = self._unblocking
        self.tasks.insert(self._front_at, task)
        self._front_at += 1
        return task

    @contextmanager
    def unblocking(self, task_id: str) -> Iterator[None]:
        """Every task added inside this block is worked before the pending ones.

        loop/engine.py opens it around the consult that follows a BLOCKED
        task, and only that one: a task added when the ledger is empty, or
        for failures nothing owns, has nothing to jump.
        """
        self._unblocking, self._front_at = task_id, None
        try:
            yield
        finally:
            self._unblocking, self._front_at = "", None

    @contextmanager
    def fixing(self, keys: Iterable[str]) -> Iterator[None]:
        """Every task added inside this block records `keys` as its `fixes`.

        May be nested inside `unblocking`, which decides where the task goes;
        this decides only what it records (OPEN-259 D1).
        """
        self._fixing = tuple(sorted(set(keys)))
        try:
            yield
        finally:
            self._fixing = ()

    def get(self, task_id: str) -> Task | None:
        return next((task for task in self.tasks if task.id == task_id), None)

    def next_pending(self) -> Task | None:
        return next((task for task in self.tasks if task.status is TaskStatus.PENDING), None)

    def ever_held_a_task(self) -> bool:
        """True once any task has been added, whatever its status and
        whether it was later dropped (OPEN-189).

        Monotonic: `add` sets it and nothing clears it. Tells a run whose
        plan finished apart from one that never planned a task at all.
        """
        return self._ever_held

    def resumable(self) -> tuple[Task, ...]:
        """The tasks a resume would work, in the order they will be worked.

        PENDING only. BLOCKED hit two identical failure signatures
        (C6.5a) or spent its fix budget, and retrying it identically burns a
        run to reach the same place -- an exhausted task may have been
        converging, which its `convergence` field says, and the lever for
        that is `max_fix_attempts` on a fresh run (OPEN-154, OPEN-160); DONE
        and DROPPED are finished. IN_PROGRESS is deliberately
        excluded too: it means the process died mid-task, and the coder's
        partial work is already on disk for the next attempt to see.
        """
        return tuple(task for task in self.tasks if task.status is TaskStatus.PENDING)

    def counts(self) -> dict[str, int]:
        """Requested, and the terminal buckets. They always add up.

        `pending` is non-zero only when the run stopped early, which is
        precisely when the user most needs to see it (spec §6).
        """
        tally = {status.value: 0 for status in TaskStatus}
        for task in self.tasks:
            tally[task.status.value] += 1
        return {
            "requested": len(self.tasks),
            "done": tally[TaskStatus.DONE.value],
            "blocked": tally[TaskStatus.BLOCKED.value],
            "dropped": tally[TaskStatus.DROPPED.value],
            "pending": tally[TaskStatus.PENDING.value] + tally[TaskStatus.IN_PROGRESS.value],
        }

    def save(self, path: Path, request: str | None = None) -> None:
        """Write atomically: a private temp file, then os.replace.

        A crash mid-write must leave the previous ledger readable rather
        than a truncated one. This file is the only record of how far a run
        got, and it is written after every status change.

        The temp name is unique per writer (A1.71). A fixed `.tmp` is
        correct for one writer and wrong for two: deepagents runs a turn's
        tool calls concurrently, so the first os.replace consumes the file
        and the second raises FileNotFoundError. Measured on the fact
        store, whose tool is called once per fact; this one has the same
        shape and survived only because add_tasks takes a list.
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        # None means "whatever it already said". Every mid-run save passes
        # nothing, and erasing the request on each status change would
        # leave resume with nothing to compare against.
        if request is not None:
            self.request = request
        self.saved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        payload = {
            "request": self.request,
            "saved_at": self.saved_at,
            # OPEN-189: a monotonic flag, serialised so --continue can tell a
            # finished plan from one that never planned. Distinct from
            # len(tasks) -- see the field's own comment.
            "ever_held_a_task": self._ever_held,
            # OPEN-189: run-level failures with no task to carry them.
            "run_errors": list(self.run_errors),
            "tasks": [{**asdict(task), "status": task.status.value} for task in self.tasks],
        }
        temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(temporary, path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise

    @classmethod
    def load(cls, path: Path) -> Ledger:
        """Read a ledger, or an empty one when the file is absent."""
        path = Path(path)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        tasks = [
            Task(
                id=entry["id"],
                description=entry["description"],
                status=TaskStatus(entry["status"]),
                attempts=entry.get("attempts", 0),
                files_touched=tuple(entry.get("files_touched", ())),
                last_signature=entry.get("last_signature"),
                note=entry.get("note", ""),
                halts=tuple(entry.get("halts", ())),
                run_errors=tuple(entry.get("run_errors", ())),
                dependency_gates=tuple(entry.get("dependency_gates", ())),
                left_out=tuple(entry.get("left_out", ())),
                convergence=entry.get("convergence", ""),
                context_overflows=entry.get("context_overflows", 0),
                unblocks=entry.get("unblocks", ""),
                fixes=tuple(entry.get("fixes", ())),
                start_failures=tuple(entry.get("start_failures", ())),
                rechecks=tuple(entry.get("rechecks", ())),
                # .get, not [...]: a ledger written by an older Rudra is a
                # volatile file, but a run in flight during an upgrade
                # must not crash on it.
                seconds=entry.get("seconds", 0.0),
                redo_reasons=tuple(entry.get("redo_reasons", ())),
                worktree=entry.get("worktree", ""),
                block_gate_output=entry.get("block_gate_output", ""),
                block_packages=tuple(entry.get("block_packages", ())),
            )
            for entry in payload.get("tasks", [])
        ]
        return cls(
            tasks=tasks,
            request=payload.get("request", ""),
            saved_at=payload.get("saved_at", ""),
            run_errors=tuple(payload.get("run_errors", ())),
            # OPEN-189: restore defensively. A ledger.json written before the
            # flag existed carries no key; len(tasks) > 0 is the honest
            # inference for it, and --continue must read such a file.
            _ever_held=payload.get("ever_held_a_task", len(tasks) > 0),
        )


__all__ = ["Ledger", "Task", "TaskStatus"]
