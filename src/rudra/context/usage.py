"""What one run spent, per role.

One accumulator per run, shared by reference the way the ledger and the
fact store are (loop/ledger.py, facts/store.py): every agent mutates the
same object, and the panel reads it once at the end. A copy would report a
fraction of the run.

`None` is load-bearing here. `usage_metadata` is optional on an AIMessage,
and a local endpoint may omit it. Reporting 0 for a provider that said
nothing is indistinguishable from a free run and would be read as one, so
an unreported count stays None all the way to the panel, which prints
"not reported".

Pure by rule: nothing here imports from Rudra. The middleware that feeds
it lives next door in context/middleware.py, because that one needs
langchain.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RoleUsage:
    """One role's tally for a run."""

    calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    # Prompt positions the server served from its prefix cache, summed over
    # this role's calls (OPEN-186). `None` until something reports it,
    # exactly like `input_tokens` -- a local endpoint that omits the field
    # must not read as "served nothing from cache". `new_positions` is
    # DERIVED at read time as `input_tokens - cached_input_tokens`; it is
    # never stored, because a stored derived number is a second chance to
    # disagree.
    #
    # TWO fields, and the pair is the point (the reason `writes_skipped` and
    # `writes_skipped_chars` are a pair). A sum of `None` and a sum of zeros
    # are different claims: `cached_input_tokens: 0` alone cannot tell "the
    # server served nothing from cache" from "the server never said". So
    # `cache_reads` counts how many of this role's `calls` reported the field
    # at all -- read it FIRST, and 0 means silence, not a cold cache.
    cached_input_tokens: int | None = None
    cache_reads: int = 0
    compactions: int = 0
    # How many of this role's `calls` were re-issues of a call that failed
    # transiently (OPEN-45). It has to be counted separately rather than
    # derived, because ModelRetryMiddleware sits OUTSIDE UsageMiddleware by
    # design (each attempt is one recorded call with its own duration, and
    # the backoff sleep is charged to nobody) -- so `calls` already absorbs
    # every retry and nothing distinguishes the absorbed ones. Measured: a
    # call retried twice records calls=4 against three model turns, which a
    # reader cannot tell from a miscount.
    #
    # It is also what makes OPEN-40's `seconds / calls` readable: a retried
    # call inflates the denominator with an attempt that produced no tokens.
    retries: int = 0
    # How many of this role's model calls ran OUT of retries (OPEN-46,
    # reopened). `retries` counts a failed attempt that WAS re-issued; the
    # attempt that exhausts the budget is a failure too and was counted
    # nowhere, so `p = retries / calls` was a lower bound with nothing
    # saying by how much. run14 measured 37/233 = 15.9% that way against
    # the 5.60% the item first closed on, and lost task t8 to an
    # exhaustion that left no number anywhere.
    #
    # Separate from `retries` rather than folded in, for the reason
    # reads_deduped is separate from writes_skipped: they are different
    # claims. A retry cost seconds and recovered; an exhaustion cost the
    # call, and on the subagent path it costs a task attempt
    # (loop/engine.py:463). One number carrying both would be neither.
    exhaustions: int = 0
    # What the injected recall block cost this role, in characters, summed
    # over every agent build (Step 14b, spec 4.6). Characters rather than
    # tokens because that is what render.py actually budgets in, and a
    # second approximation would only add error. It rides inside
    # input_tokens on every call, so nothing else can isolate it -- and
    # RECALL_FRACTION is a constant somebody should be able to revise with
    # evidence rather than argument.
    recall_chars: int = 0
    recall_injections: int = 0
    # What the injected project listing cost this role, in characters,
    # summed over every agent build (OPEN-39). Counted for the reason
    # recall_chars is, and the reason is sharper here: the listing is a
    # FIXED per-call cost that buys model calls with prompt tokens, so if
    # input per call rises by more than the call count falls the change is
    # a loss. Nothing else can isolate it -- it rides inside input_tokens
    # like every other part of the prompt, and CLAUDE.md 5a records that
    # system prompt growth is otherwise unmeasured.
    tree_chars: int = 0
    tree_injections: int = 0
    # Guarded reads this role repeated with identical arguments, and
    # nothing in between that could have changed the answer, which
    # RepeatGuardMiddleware answered instead of running (OPEN-39 Phase 2).
    # Counted for the reason tree_chars is, and it is the same question
    # asked from the other side: the listing buys model calls WITH prompt
    # tokens, and this one takes model calls back for nothing. Run
    # 83f34f50210c made 41 re-reads over 6 distinct files -- 22% of its
    # counted time -- and the only way anyone knew was a script run by hand
    # over a debug log, three separate times.
    reads_deduped: int = 0
    # Writes this role emitted whose bytes were already on disk, which
    # RepeatGuardMiddleware refused instead of performing (OPEN-60 Half A),
    # and what those payloads would have cost.
    #
    # TWO fields, and the pair is the point. `writes_skipped` mirrors
    # reads_deduped -- a call that never happened leaves no mark on tokens,
    # seconds or tool results -- but this item's claim is OUTPUT tokens, the
    # expensive kind, and a bare count of 3 cannot tell 300 characters from
    # 34,000. Measured over five runs before the rule existed: 30 of 127
    # writes were byte-identical rewrites, ~93,280 characters; run9
    # re-emitted 33% of everything it wrote.
    #
    # Characters rather than tokens for the reason recall_chars is: that is
    # what is actually counted here, and a second approximation would only
    # add error.
    writes_skipped: int = 0
    writes_skipped_chars: int = 0
    # Edits whose `old_string` carried `read_file`'s two-space gutter as
    # indentation, repaired against the file's own bytes before the tool ran
    # (OPEN-92, GutterIndentMiddleware).
    #
    # Counted because the fix is invisible in every other number: a repaired
    # edit looks exactly like an edit that was right the first time. Without
    # it, "did this item pay for itself" is answerable only by a hand-written
    # parser over a debug log -- which is the thing CLAUDE.md §8a exists to
    # stop. Before the repair, seven of run fc543fb2b82f's seven coder edits
    # failed and two invocations were killed by the repeat guard.
    edits_reindented: int = 0
    # Task lists refused by add_tasks for cutting one file into several
    # tasks (OPEN-90, loop/decomposition.py). At most one per run.
    #
    # Counted for edits_reindented's reason: what the guard prevents is a
    # coder invocation that never happens, and an invocation that never
    # happens leaves no mark on calls, seconds or tokens -- so without this
    # number "did the guard fire on this run?" is answerable only by
    # grepping a debug log, which is what §8a exists to stop. Read it beside
    # ledger.json: a run with `plans_refused: 1` and no `files_touched: []`
    # task is this item working.
    plans_refused: int = 0
    # Writes carrying a project-absolute path into source a real interpreter
    # later runs, explained in the tool's own result (OPEN-93,
    # ContentPathMiddleware).
    #
    # Counted for edits_reindented's and plans_refused's reason, and read
    # against them: 0 means the `_PATH_RULES` block kept the model off the
    # bad spelling, >=1 means the prompt missed and the middleware caught it.
    # Either is a pass; only this number says which half did the work. In run
    # `2cde3406f7d6` the literal `/src/iphone15.html` cost the entire run --
    # 2,132 s, 0 of 2 tasks -- and left no mark on calls, seconds or tokens.
    content_paths_flagged: int = 0
    # Writes refused because their content was the model's closing summary
    # rather than the file (OPEN-97, FixWriteParamsMiddleware).
    #
    # Counted for edits_reindented's and content_paths_flagged's reason, and
    # read the opposite way round: those two say a repair happened, this one
    # says bytes never reached disk. A false positive here is a REFUSED REAL
    # WRITE, so the paired `prose-write` notice names the path -- check the
    # first one by hand before trusting the count. In run `2cde3406f7d6` the
    # unrefused write replaced 24,800 bytes of finished HTML with 329 bytes
    # of English and cost ~394 s, 18% of the run.
    writes_rejected_as_prose: int = 0
    # One write refused for putting Python under a name the test runner will
    # never collect (OPEN-99, TestExtensionMiddleware). Only the tester's
    # stack carries that guard, so a non-zero value under any other role is
    # itself a defect.
    #
    # Read it the same way as writes_rejected_as_prose: 0 means the tester
    # named its file correctly, and above 0 means it did not and was stopped
    # before the bytes landed. A false positive here is a REFUSED REAL WRITE,
    # so the paired `test-extension` notice names the path -- check the first
    # one by hand before trusting the count. In run `5775ba1f9855` the
    # unrefused write cost the tester's whole 404.4 s invocation and left the
    # run DONE with a `passed` gate and zero runnable tests.
    test_writes_rejected: int = 0
    # Planner stages stopped by one of `_stream_planner_turn`'s bounds
    # (OPEN-100). Only the planner has stages, so a non-zero value under any
    # other role is itself a defect.
    #
    # Counted for plans_refused's reason: a halt ENDS spending, and what did
    # not get spent leaves no mark on calls, seconds or tokens -- the run
    # simply looks smaller. Read it beside the `planner-guard` NOTICE in
    # `debug-<id>.jsonl`, which carries WHICH bound fired: "40 tool calls" is
    # a loop and "over the 1200s limit" is a slow provider or a loop. In run
    # `d8f742805b9b` no bound existed at all and the stage was ended by a
    # human pressing Ctrl-C after 1092 s and zero files.
    planner_halts: int = 0
    # Planner `write_file`/`edit_file`/`delete` calls answered with the route
    # rather than with upstream's tool-list echo (OPEN-100,
    # PlannerWriteMiddleware). Planner-only, like planner_halts.
    #
    # Read it beside planner_halts and against the model's output tokens: the
    # attempt itself is cheap and what it FOLLOWS is not -- in run
    # `d8f742805b9b` each of the two refused calls came after a model call
    # emitting a complete HTML document, 140.6 s and 151.9 s. A run where this
    # is 1 and no further HTML is generated is the refusal working; a run
    # where it climbs is the refusal being read and ignored, and is worth
    # knowing before the next prompt attempt is argued for.
    planner_writes_refused: int = 0
    # Calls to a shell- or completion-shaped tool this agent does not have --
    # `bash`, `exit` -- answered with the route rather than langgraph's
    # tool-list echo (OPEN-103, ToolRouteMiddleware). Subagent roles only.
    #
    # Read it per invocation, beside the `tool-route` NOTICE: one is the route
    # working, and three in a row still halt the invocation, because the
    # answer is counted as a tool failure on purpose. In run `f845b496a2aa`
    # the unrouted echo came back 17 times and killed 3 of 4 coder
    # invocations, 487.5 s of the coder's 1565.8 s.
    tool_routes_answered: int = 0
    # Automatic compactions refused for shedding nothing worth a model call
    # (OPEN-203, TailAwareSummarizationMiddleware). Every role that compacts.
    #
    # Counted for plans_refused's reason, and it is the only number that can
    # show this guard at all: a refusal makes no model call, so it leaves no
    # mark on `calls`, `seconds`, `input_tokens` or `compactions` -- the run
    # simply looks smaller and faster. Read it beside the `summary-cutoff`
    # NOTICE, which carries the tokens the refused cutoff would have shed and
    # the tail it would have left. In run `77e3d0440c40` four unrefused
    # compactions cost ~610 s of a 4,249 s run, shed ~4 % of the conversation
    # each, and one of them replaced the tester's verbatim task request with a
    # 250-token summary of it.
    summaries_refused: int = 0
    # Invocations that failed with a context overflow -- the local pre-send
    # ceiling (PromptTooLong) or the server's ContextTooLong (item 1b). The
    # durable record of the window refusal: the invocation made no useful call,
    # so without this number a run that overshot the window and one that did not
    # read the same. Read it beside the `context-overflow` NOTICE, which names
    # the counted size and the window. A climbing count on one run means the
    # seed is too heavy for the window, not that the model misbehaved.
    context_overflows: int = 0
    # Coder attempts that changed no file (OPEN-259 D2). One count is one
    # attempt, not one task: a task that spends three empty attempts adds 3.
    # The attempt cost a model call and left nothing on disk, so the file
    # counters above cannot show it. Read it beside the `empty-attempt`
    # NOTICE, which names the same attempt. An attempt whose gate escalates is
    # not counted: the run stops first.
    empty_attempts: int = 0
    # Writes refused for being a file whose only content announces that the
    # work is finished -- `COMPLETION`, `DONE`, `task_complete.txt` at the
    # project root (OPEN-104, FixWriteParamsMiddleware). Writer roles only.
    #
    # Read it beside tool_routes_answered: both measure a model reaching for a
    # completion signal other than stopping, one as a tool and one as a file.
    # A false positive here is a REFUSED REAL WRITE, so the paired
    # `completion-file` notice names the path -- check the first one by eye.
    # In run `f845b496a2aa` the unrefused file reached the user's project
    # root twice and nothing counted it.
    completion_files_refused: int = 0
    # Writes refused for creating `tmp/` in a project that has none -- the
    # model's `/tmp/...`, which under virtual_mode=True is the project's
    # (OPEN-157, FixWriteParamsMiddleware). Writer roles only. In run
    # `4989aefefacb` two such completion files reached the user's project.
    # A false positive is a REFUSED REAL WRITE: the `scratch-write` notice
    # names the path.
    scratch_writes_refused: int = 0
    # `execute` results in which pip refused to install outside a virtualenv,
    # explained in-band by ExecuteGuardMiddleware (OPEN-120). The tester in
    # practice -- the one role holding `execute`.
    #
    # One per invocation is PIP_REQUIRE_VIRTUALENV working and the note being
    # read; a number that climbs is the note being ignored. In run
    # `a04f89bd2ed6`, before the floor existed, the same attempt downgraded
    # Flask and SQLAlchemy in the machine's own Python and nothing counted it.
    installs_refused: int = 0
    # `execute` commands that named this project's path with a leading "/" --
    # the virtual spelling the FILE TOOLS use -- and were answered with the
    # relative one instead of only `/bin/sh`'s error (OPEN-151,
    # ExecuteGuardMiddleware). The tester's in practice: all three archived
    # hits are its.
    #
    # Counted because what this prevents is a tool FAILURE that never happens,
    # and each of run G2's two cost a third of `MAX_CONSECUTIVE_FAILURES`. One
    # or two per invocation is the note being read; a number that climbs is the
    # note being ignored, which is OPEN-17's evidence rather than an argument.
    commands_explained: int = 0
    # `ls`/`read_file`/`glob`/`grep` calls on a planner stage built without
    # file tools because the project holds nothing to read, answered with the
    # route rather than langgraph's tool-list echo (OPEN-116,
    # GreenfieldReadMiddleware). Planner-only, like planner_writes_refused.
    #
    # 0 on a greenfield run is the absence working; one per stage is the
    # habit meeting the route; a number that climbs within a stage is the
    # route being read and ignored -- counted as tool failures, three in a row
    # still halt the stage. Before this, run `8f160d92c6da` spent 2191.3 s of
    # 4088.0 on six such calls, and they succeeded.
    greenfield_reads_answered: int = 0
    # Upgrade-guard diagnostics (Phase 1): a task refused or overridden
    # because the knowledge graph holds a failed run of the same upgrade, and
    # the graph edges a run wrote. What a refusal prevents is a coder
    # invocation that never happens, which leaves no mark on calls or seconds.
    upgrade_guards_fired: int = 0
    upgrade_overrides: int = 0
    kg_edges_written: int = 0
    # Completions this role had cut off by an output cap -- the provider
    # reported finish_reason length/max_tokens (OPEN-190). The first output
    # bounds Rudra has ever set, so a truncation must be a number, not a
    # symptom somebody re-derives: a coder write cut at its cap is a broken
    # file the gate then blames on the model, when the cause is a cap Rudra
    # chose. A non-zero count on a role means raise its cap, not distrust the
    # model. Read it beside the `truncated` NOTICE in debug-<id>.jsonl, which
    # names the role, and the `model_call` record's `"truncated": true`, which
    # names the call.
    truncations: int = 0
    # Wall clock this role spent inside model calls, in seconds (C9.6).
    # Measured by Rudra rather than reported by a provider, which makes it
    # the one number that is always there: token counts are frequently
    # absent on local backends, which is what _add's None handling exists
    # for.
    #
    # There is deliberately NO cost field, and S15.2 makes that permanent:
    # Rudra is free, the provider bill is the user's, and a bundled price
    # table would go stale silently and be wrong for OpenRouter, vLLM and
    # every proxy. A wrong number is worse than no number.
    seconds: float = 0.0


def _add(total: int | None, reported: int | None) -> int | None:
    """Sum what was reported, leaving never-reported as None."""
    if reported is None:
        return total
    return reported if total is None else total + reported


# Below this, a wall/monotonic disagreement is a clock adjustment rather
# than a suspended machine, and a line in every panel would be noise
# (OPEN-53). NTP steps in seconds; idle sleep costs minutes -- run10's
# three gaps were 900s, 900s and 1800s against a 0.4s baseline for every
# other task boundary in the run.
SUSPENDED_NOTICE_SECONDS = 60.0


@dataclass
class RunUsage:
    """Every model call this run made, grouped by role.

    It also holds the run's two start clocks, because it is already the
    one object built at run start and shared by reference -- a second
    object for two floats would be a second thing to thread through
    `create_main_agent`.

    `started_wall` and `started_mono` are both captured, and the pair is
    the whole point of OPEN-53. EVERY clock in Rudra is `monotonic` or
    `perf_counter` (trace/stream.py:109, loop/engine.py:398,
    subagents/runner.py:324, context/middleware.py:60, llm/probe.py:127),
    and on macOS both are `mach_absolute_time()`, which does not tick
    while the machine is suspended. So the instruments are honest and
    consistent, and a user comparing them against a stopwatch sees a
    quarter of the run -- run10 was 4888s of clock over 1243s of counted
    time, and three sessions read that as a missing instrument before
    `pmset -g log` put Deep Idle sleep in exactly the three gaps.
    """

    per_role: dict[str, RoleUsage] = field(default_factory=dict)
    started_wall: float = field(default_factory=time.time)
    started_mono: float = field(default_factory=time.monotonic)

    # Which roles' endpoints have actually ANSWERED a call this run
    # (OPEN-61). Here for the reason the two clocks above are here: this is
    # already the one object built at run start and shared by reference,
    # and a second object for one set would be a second thing to thread
    # through `create_main_agent`. It is deliberately NOT in `as_dict` --
    # it is run state a retry policy reads, not an accounting number
    # anything reports, and `usage.json`'s schema is read by scripts in
    # this repo's own ledger.
    #
    # A ROLE and not a model id, because a role is what every construction
    # site already has. Two roles sharing one spec each answer for
    # themselves, which errs toward the old behaviour rather than away
    # from it.
    served_roles: set[str] = field(default_factory=set)

    # What each role believes is on disk at each path, as a digest of the
    # last content it successfully wrote there (OPEN-62 6a). Here for the
    # reason `served_roles` above is here, and it is the same problem: the
    # belief has to outlive the agent, because `subagents/runner.py:263`
    # builds a fresh middleware on every dispatch and run13 spent two whole
    # coder invocations re-emitting files a previous task had written.
    #
    # Keyed by ROLE, because the coder and the tester write different files
    # for different reasons and a shared unkeyed map would let either
    # silence the other. Deliberately NOT in `as_dict`: run state a guard
    # reads, not an accounting number anything reports, and `usage.json`'s
    # schema is read by scripts in this repo's own ledger.
    write_beliefs: dict[str, dict[str, str]] = field(default_factory=dict)

    # What building and syncing the project's .venv cost (OPEN-120): one per
    # command testing/project_env.py ran, and their seconds. Run-level rather
    # than per role because no agent ran them -- Rudra did, before a gate run
    # -- and a first task whose time went to `pip install` must be
    # answerable from usage.json alone (CLAUDE.md §8a).
    env_syncs: int = 0
    env_sync_seconds: float = 0.0
    # Gates whose only failures were undeclared packages, each of which gave
    # its attempt back (OPEN-161). Run-level for `env_syncs`' reason: the
    # refund is Rudra's decision about the budget, not anything a role did.
    dependency_gates: int = 0
    # Gates that still showed some of the failures a task was added to fix,
    # its `fixes` (OPEN-259 D1, owner 2026-12-30). Each is also a
    # `fixes-still-failing` NOTICE naming the task and those failures.
    # Run-level for `dependency_gates`' reason: it is the loop's verdict on a
    # gate, not anything a role did.
    fixes_still_failing: int = 0
    # Re-checks of a BLOCKED task, and how many of them passed (OPEN-259 D3,
    # owner 2026-12-30). Run-level for `dependency_gates`' reason: the loop
    # judges them, not any role. Each line behind the counts is appended to
    # the task's `rechecks` in ledger.json (CLAUDE.md §8a shape 4).
    rechecks: int = 0
    rechecks_passed: int = 0
    # The optimistic worktree-parallel batch's diagnostics (Vaayu fan-out,
    # Layer 1). Run-level for `env_syncs`' reason: the scheduler, not any one
    # role, fans out, creates worktrees and redoes a collided merge.
    #   parallel_tasks   -- the largest batch dispatched concurrently so far
    #   worktrees_created -- every isolated checkout this run made
    #   merge_conflicts  -- every merge-back that conflicted and sent its task
    #                        back to PENDING to redo
    # On today's serial path (cap == 1, or a non-git project) all three stay
    # zero, so `usage.json` says plainly whether the run fanned out at all.
    parallel_tasks: int = 0
    worktrees_created: int = 0
    merge_conflicts: int = 0

    def beliefs_for(self, role: str) -> dict[str, str]:
        """`role`'s write-belief map, created on first use.

        Returned live and mutated in place by the caller, which is what
        makes one map shared across every middleware instance this run
        builds for that role.
        """
        if role not in self.write_beliefs:
            self.write_beliefs[role] = {}
        return self.write_beliefs[role]

    def record_served(self, role: str) -> None:
        """A model call by `role` returned -- the endpoint serves it."""
        self.served_roles.add(role)

    def has_served(self, role: str) -> bool:
        """Has `role`'s endpoint answered at least one call this run?"""
        return role in self.served_roles

    def record_env_sync(self, seconds: float) -> None:
        """One command that built or synced the project's .venv (OPEN-120)."""
        self.env_syncs += 1
        self.env_sync_seconds += max(0.0, float(seconds))

    def record_dependency_gate(self) -> None:
        """One gate that failed only on undeclared packages (OPEN-161)."""
        self.dependency_gates += 1

    def record_fixes_still_failing(self) -> None:
        """One gate that still showed some of a task's `fixes` (OPEN-259 D1)."""
        self.fixes_still_failing += 1

    def record_recheck(self, passed: bool) -> None:
        """One re-check of a BLOCKED task, and its verdict (OPEN-259 D3)."""
        self.rechecks += 1
        if passed:
            self.rechecks_passed += 1

    def record_parallel_batch(self, n: int) -> None:
        """A batch of `n` tasks dispatched concurrently; keep the max seen.

        A max rather than a sum: the question this answers is "how wide did
        this run ever fan out", not "how many tasks ran in parallel over the
        whole run". Negative or junk `n` cannot lower a prior peak.
        """
        try:
            self.parallel_tasks = max(self.parallel_tasks, int(n))
        except (TypeError, ValueError):  # a diagnostic must not end a run
            pass

    def record_worktrees_created(self, n: int) -> None:
        """`n` isolated checkouts were created for a parallel batch."""
        try:
            self.worktrees_created += max(0, int(n))
        except (TypeError, ValueError):  # a diagnostic must not end a run
            pass

    def record_merge_conflict(self) -> None:
        """One merge-back conflicted and sent its task back to PENDING."""
        self.merge_conflicts += 1

    def _slot(self, role: str) -> RoleUsage:
        if role not in self.per_role:
            self.per_role[role] = RoleUsage()
        return self.per_role[role]

    def record(
        self,
        role: str,
        *,
        input_tokens: int | None,
        output_tokens: int | None,
        cached_tokens: int | None = None,
        seconds: float = 0.0,
    ) -> None:
        """One model call by `role`, with whatever the provider reported.

        `seconds` defaults to 0.0 rather than None because, unlike the
        token counts, it is never "not reported" -- a caller that does not
        measure simply contributes nothing to the total.

        `cached_tokens` is the prefix-cache hit count (OPEN-186), summed
        through `_add` so a never-reported count stays `None` the way
        `input_tokens` does; `cache_reads` counts only the calls that
        reported it, so silence stays distinguishable from a reported zero.
        """
        slot = self._slot(role)
        slot.calls += 1
        slot.input_tokens = _add(slot.input_tokens, input_tokens)
        slot.output_tokens = _add(slot.output_tokens, output_tokens)
        slot.cached_input_tokens = _add(slot.cached_input_tokens, cached_tokens)
        if cached_tokens is not None:
            slot.cache_reads += 1
        slot.seconds += seconds

    def model_time(self, role: str) -> tuple[int, float]:
        """`role`'s model calls and seconds so far, for a caller to difference.

        OPEN-113: a time bound knows how long its span ran and nothing about
        where the time went. Read-only and creates no slot, so a role that
        has not called yet answers `(0, 0.0)` without appearing in
        `usage.json`.
        """
        slot = self.per_role.get(role)
        return (0, 0.0) if slot is None else (slot.calls, slot.seconds)

    def record_recall(self, role: str, chars: int) -> None:
        """One recall block injected into `role`'s prompt."""
        slot = self._slot(role)
        slot.recall_chars += int(chars)
        slot.recall_injections += 1

    def record_tree(self, role: str, chars: int) -> None:
        """One project listing injected into `role`'s prompt.

        Mirrors record_recall, injections included: the average size of one
        listing is what says whether TREE_MAX_ENTRIES is set right, and a
        total alone cannot give it.
        """
        slot = self._slot(role)
        slot.tree_chars += int(chars)
        slot.tree_injections += 1

    def record_dedupe(self, role: str) -> None:
        """One repeated guarded read answered by the guard, not the tool.

        Mirrors record_retry: both count something Rudra did on the run's
        behalf that `calls` cannot show -- and this one is invisible in
        every other number, since a call that never happens leaves no
        trace in tokens, seconds or tool results.
        """
        self._slot(role).reads_deduped += 1

    def record_truncation(self, role: str) -> None:
        """One of this role's completions cut off by an output cap (OPEN-190).

        Mirrors record_dedupe: a count of something the run must surface that
        no other field shows -- a truncated completion is otherwise
        indistinguishable from a model that simply stopped, which is the bug
        this makes visible (the gate would blame the model for a cap Rudra set).
        """
        self._slot(role).truncations += 1

    def record_write_skipped(self, role: str, chars: int) -> None:
        """One no-op rewrite the guard refused, and what it would have cost.

        Deliberately NOT folded into record_dedupe. OPEN-39 Phase 2's
        saving is re-reads avoided and this one is rewrites avoided; the
        two are different claims about different tools, and one number
        carrying both would be neither -- which is the sentence
        record_dedupe's own docstring already makes about retries.
        """
        slot = self._slot(role)
        slot.writes_skipped += 1
        slot.writes_skipped_chars += int(chars)

    def record_edit_reindented(self, role: str) -> None:
        """One `edit_file` whose gutter-indented `old_string` was repaired.

        Mirrors record_dedupe and record_write_skipped: something Rudra did
        on the run's behalf that no other number can show. A repaired edit is
        indistinguishable from a correct one in tokens, seconds and tool
        results -- and the failure it replaces cost a full model round trip
        each time, three of them before the repeat guard killed the
        invocation (OPEN-92).
        """
        self._slot(role).edits_reindented += 1

    def record_plan_refused(self, role: str) -> None:
        """One add_tasks list refused for decomposing below the file level.

        Bounded at one per run by `Ledger.decomposition_refused`, so a
        value above 1 means a second run's planner shares this store --
        which nothing does today, and would be worth knowing if it ever
        did (OPEN-90).
        """
        self._slot(role).plans_refused += 1

    def record_content_path_flagged(self, role: str) -> None:
        """One write whose content named this project with a leading "/".

        Mirrors record_edit_reindented: something Rudra explained on the
        run's behalf that no other number can show. The failure it heads off
        is silent at write time and total at run time -- the gate reports a
        test failure, and nothing in that report says the test's path is what
        is wrong (OPEN-93).
        """
        self._slot(role).content_paths_flagged += 1

    def record_write_rejected_as_prose(self, role: str) -> None:
        """One write refused for carrying a summary instead of a file.

        Mirrors record_content_path_flagged with the outcome inverted: that
        one annotates a write that happened, this one counts one that did
        not. Read it beside the run's deliverable -- 0 means the model never
        tried it, and anything above 0 means it did and was stopped before
        the bytes landed (OPEN-97).
        """
        self._slot(role).writes_rejected_as_prose += 1

    def record_test_write_rejected(self, role: str) -> None:
        """One test file refused for a name the runner cannot collect.

        What this prevents leaves no other mark: a test that would have been
        written, never collected, and reported `passed` by a gate that found
        no stack at all. `calls`, `seconds` and the token counts are all
        identical either way, which is why the counter exists (OPEN-99).
        """
        self._slot(role).test_writes_rejected += 1

    def record_planner_halt(self, role: str) -> None:
        """One planner stage stopped by a bound rather than by finishing.

        Mirrors record_plan_refused, with the subject one layer up: that one
        counts a task list Rudra refused, this one a whole stage Rudra ended.
        `_stream_planner_turn`'s return value is discarded by its only caller,
        so before this a halted stage was indistinguishable from a completed
        one in every record the run produces (OPEN-100).
        """
        self._slot(role).planner_halts += 1

    def record_planner_write_refused(self, role: str) -> None:
        """One planner write answered with the route instead of the echo.

        Mirrors record_write_rejected_as_prose one agent up: both count bytes
        that never reached disk. The difference is that here they never could
        have -- the tool is not registered on this stack at all -- so what the
        counter measures is how often the model looked for a route it did not
        have (OPEN-100).
        """
        self._slot(role).planner_writes_refused += 1

    def record_tool_route_answered(self, role: str) -> None:
        """One call to a tool this agent lacks, answered with the route.

        Mirrors record_planner_write_refused on the subagent stack. The
        routed call costs what the echo did in calls, seconds and tokens, so
        without this a run where the route worked and one where it was
        ignored read the same (OPEN-103).
        """
        self._slot(role).tool_routes_answered += 1

    def record_summary_refused(self, role: str) -> None:
        """One automatic compaction refused for shedding nothing (OPEN-203).

        The mirror of `record_compaction`, and the pair is the point: that one
        counts a compaction the MODEL asked for, this one counts a compaction
        Rudra declined to pay for. Neither is visible in `calls` or `seconds`
        -- a refusal makes no call at all -- so a run where the guard fired
        and one where compaction was simply never triggered read the same
        without this number.
        """
        self._slot(role).summaries_refused += 1

    def record_context_overflow(self, role: str) -> None:
        """One invocation that failed because the prompt exceeded the window.

        The local pre-send ceiling (PromptTooLong) or the server's
        ContextTooLong (item 1b). The durable §8a record: the invocation made no
        useful call, so a run that overshot the window would otherwise just look
        smaller. Paired with the `context-overflow` NOTICE naming the size.
        """
        self._slot(role).context_overflows += 1

    def record_empty_attempt(self, role: str) -> None:
        """One coder attempt that changed no file (OPEN-259 D2).

        The attempt cost a model call and left no file behind, so nothing else
        in usage.json shows it. Paired with the `empty-attempt` NOTICE, which
        names the same attempt in the run log.
        """
        self._slot(role).empty_attempts += 1

    def record_greenfield_read_answered(self, role: str) -> None:
        """One file read on a toolless greenfield stage, answered with the route.

        Mirrors record_planner_write_refused: the tool is not registered on
        that stage, so the counter measures how often the model reached for
        it anyway (OPEN-116).
        """
        self._slot(role).greenfield_reads_answered += 1

    def record_upgrade_guard(self, role: str) -> None:
        """One task the upgrade guard found a known-bad edge for."""
        self._slot(role).upgrade_guards_fired += 1

    def record_upgrade_override(self, role: str) -> None:
        """One guarded task the user (or --allow-known-bad) chose to run."""
        self._slot(role).upgrade_overrides += 1

    def record_kg_edge(self, role: str) -> None:
        """One knowledge-graph edge written (a superseding success)."""
        self._slot(role).kg_edges_written += 1

    def record_completion_file_refused(self, role: str) -> None:
        """One write refused for announcing completion instead of being a file.

        Mirrors record_write_rejected_as_prose: both count bytes that never
        reached disk, and neither leaves a mark on calls, seconds or tokens.
        That one's prose was aimed at a deliverable; this one's at a file the
        task never asked for (OPEN-104).
        """
        self._slot(role).completion_files_refused += 1

    def record_scratch_write_refused(self, role: str) -> None:
        """One write refused for creating a `tmp/` the project lacks (OPEN-157)."""
        self._slot(role).scratch_writes_refused += 1

    def record_install_refused(self, role: str) -> None:
        """One `pip install` refused for running outside a virtualenv (OPEN-120)."""
        self._slot(role).installs_refused += 1

    def record_command_path_explained(self, role: str) -> None:
        """One failed command whose `/`-path was this project's, explained (OPEN-151).

        The inverse of `content_paths_flagged`: that one is a virtual path
        written INTO a file, this one is a virtual path typed into a shell.
        """
        self._slot(role).commands_explained += 1

    def record_compaction(self, role: str) -> None:
        """One `compact_conversation` call by `role`.

        Tool-driven only. deepagents' automatic summarization fires without
        passing through any Rudra middleware, so it is not counted here and
        this number must not be read as "every time context was shed".
        """
        self._slot(role).compactions += 1

    def record_retry(self, role: str) -> None:
        """One model call by `role` re-issued after a transient failure.

        Mirrors record_compaction, and the mirror is the point: both count
        something Rudra did on the run's behalf that `calls` alone cannot
        show. Called by ModelRetryMiddleware once per retry ACTUALLY MADE;
        the give-up is `record_exhaustion`'s, and the two are separate
        because a retry recovered and an exhaustion did not.
        """
        self._slot(role).retries += 1

    def record_exhaustion(self, role: str) -> None:
        """One model call by `role` that ran out of retries (OPEN-46).

        Mirrors record_retry, and the pair is what makes the run's failure
        rate computable at all: `p = (retries + exhaustions) / calls`,
        where before this the numerator silently dropped every attempt
        that was not re-issued.

        Called by ModelRetryMiddleware on the give-up. That used to report
        nothing, on the reasoning that ProviderUnavailable "reaches the
        user as a sentence" -- true on the planner and single-shot paths,
        and false on the subagent one, where subagents/runner.py:264
        catches it into a result string.
        """
        self._slot(role).exhaustions += 1

    def suspended_seconds(self, *, wall_now: float, mono_now: float) -> float:
        """Seconds of this run the process was not running.

        Not an estimate. The wall clock counts suspended time and the
        monotonic clock does not, so their difference is exactly it --
        which is why there is no threshold here and no platform check.

        Clamped at zero because `time.time()` is not monotonic: an NTP
        step backwards would otherwise render as negative sleep, and a
        panel that prints one is worse than a panel that prints none.

        Both "now" values are arguments rather than read here, so this is
        pure and testable without patching the clock -- the same reason
        budget.py takes a config rather than reading one.
        """
        return max(0.0, (wall_now - self.started_wall) - (mono_now - self.started_mono))

    def roles(self) -> tuple[str, ...]:
        """Roles in the order they first appeared -- the run's own order."""
        return tuple(self.per_role)

    def as_dict(self) -> dict[str, dict[str, Any]]:
        """A JSON-writable snapshot. None survives as null, never as 0."""
        return {
            role: {
                "calls": tally.calls,
                "input_tokens": tally.input_tokens,
                "output_tokens": tally.output_tokens,
                "cached_input_tokens": tally.cached_input_tokens,
                "cache_reads": tally.cache_reads,
                "compactions": tally.compactions,
                "retries": tally.retries,
                "exhaustions": tally.exhaustions,
                "recall_chars": tally.recall_chars,
                "recall_injections": tally.recall_injections,
                "tree_chars": tally.tree_chars,
                "tree_injections": tally.tree_injections,
                "reads_deduped": tally.reads_deduped,
                "writes_skipped": tally.writes_skipped,
                "writes_skipped_chars": tally.writes_skipped_chars,
                "edits_reindented": tally.edits_reindented,
                "plans_refused": tally.plans_refused,
                "content_paths_flagged": tally.content_paths_flagged,
                "writes_rejected_as_prose": tally.writes_rejected_as_prose,
                "test_writes_rejected": tally.test_writes_rejected,
                "planner_halts": tally.planner_halts,
                "planner_writes_refused": tally.planner_writes_refused,
                "tool_routes_answered": tally.tool_routes_answered,
                "summaries_refused": tally.summaries_refused,
                "context_overflows": tally.context_overflows,
                "empty_attempts": tally.empty_attempts,
                "completion_files_refused": tally.completion_files_refused,
                "scratch_writes_refused": tally.scratch_writes_refused,
                "installs_refused": tally.installs_refused,
                "commands_explained": tally.commands_explained,
                "greenfield_reads_answered": tally.greenfield_reads_answered,
                "upgrade_guards_fired": tally.upgrade_guards_fired,
                "upgrade_overrides": tally.upgrade_overrides,
                "kg_edges_written": tally.kg_edges_written,
                "truncations": tally.truncations,
                "seconds": round(tally.seconds, 3),
            }
            for role, tally in self.per_role.items()
        }

    def as_log(
        self, *, wall_now: float | None = None, mono_now: float | None = None
    ) -> dict[str, Any]:
        """The shape written to usage.json: the roles, and the run itself.

        The roles are NESTED under `roles` rather than given a `run`
        sibling, and that is deliberate. A top-level `run` beside `coder`
        and `planner` is counted as a fifth role by anything that iterates
        the file -- including the reproduction scripts in this project's
        own ledger. Nesting breaks every reader once, loudly, at the point
        the schema changed; a sibling key would go on quietly producing a
        wrong total for as long as anybody kept summing it.

        `as_dict` is unchanged and still returns the roles alone: the
        panel reads that one, the file reads this one, and neither has to
        carry the other's concern.
        """
        wall_now = time.time() if wall_now is None else wall_now
        mono_now = time.monotonic() if mono_now is None else mono_now
        return {
            "roles": self.as_dict(),
            "run": {
                "wall_seconds": round(wall_now - self.started_wall, 3),
                "counted_seconds": round(mono_now - self.started_mono, 3),
                "suspended_seconds": round(
                    self.suspended_seconds(wall_now=wall_now, mono_now=mono_now), 3
                ),
                "env_syncs": self.env_syncs,
                "env_sync_seconds": round(self.env_sync_seconds, 3),
                "dependency_gates": self.dependency_gates,
                "fixes_still_failing": self.fixes_still_failing,
                "rechecks": self.rechecks,
                "rechecks_passed": self.rechecks_passed,
                "parallel_tasks": self.parallel_tasks,
                "worktrees_created": self.worktrees_created,
                "merge_conflicts": self.merge_conflicts,
            },
        }


PROVIDER_BOUND_SHARE = 80
"""Percent of a halted span spent inside model calls at which the halt says
the time went to latency rather than to tool work (OPEN-113).

Arithmetic, not a guess about causes: at 80% the tools, approvals and Rudra
together had at most a fifth of the clock, so no change to them could have
kept the span under its bound. Run `8f160d92c6da`'s two halted stages were
99.98% and 99.99%.
"""


def model_time_of(usage: Any, role: str) -> tuple[int, float] | None:
    """`usage.model_time(role)`, or None when nothing is counting.

    Duck-typed and swallowing for the reason every reader of `usage` is: the
    halt this feeds must fire whether or not its diagnostic can be built.
    """
    if usage is None:
        return None
    try:
        calls, seconds = usage.model_time(role)
        return int(calls), float(seconds)
    except Exception:  # noqa: BLE001 - a diagnostic must not end a run
        return None


def model_wait_note(usage: Any, role: str, before: tuple[int, float] | None, elapsed: float) -> str:
    """How much of `elapsed` was `role` waiting on its model, as a sentence.

    OPEN-113. Both time bounds printed `<N>s ... over the <L>s limit --
    stopping after <K> tool calls.`, and their own docstrings concede that
    reads the same for a loop and for a slow provider. Run `8f160d92c6da`
    printed it twice for stages that made three tool calls each and spent
    all but a second of their time in five and four planner calls averaging
    378 s -- and the number that says so was already in this object.

    `before` is `model_time_of` taken when the span began, so a role's calls
    in an earlier stage or invocation are not charged to this one. Empty
    whenever the sentence cannot be stated truthfully: no tally, no
    snapshot, or no call inside the span.
    """
    after = model_time_of(usage, role)
    if after is None or before is None or elapsed <= 0:
        return ""
    calls = after[0] - before[0]
    seconds = after[1] - before[1]
    if calls <= 0:
        return ""
    share = min(100, round(100 * seconds / elapsed))
    plural = "call" if calls == 1 else "calls"
    note = (
        f"{seconds:.0f}s of it ({share}%) was the {role} model answering "
        f"{calls} {plural}, {seconds / calls:.0f}s each on average"
    )
    if share >= PROVIDER_BOUND_SHARE:
        return f"{note} -- the time went to model latency, not to tool work."
    return f"{note}."


def _count(value: int | None) -> str:
    return "not reported" if value is None else f"{value:,}"


def render_usage(usage: Any) -> str:
    """The usage block for a completion panel, or "" when there is none.

    Returns Rich markup. Empty string rather than a "no usage" line, on the
    facts_block precedent (facts/render.py): a section with nothing in it
    is noise in a panel the user reads at a glance.
    """
    if usage is None or not usage.roles():
        return ""

    data = usage.as_dict()
    width = max(len(role) for role in usage.roles())
    lines = []
    for role in usage.roles():
        tally = data[role]
        if tally["input_tokens"] is None and tally["output_tokens"] is None:
            # Said once, not twice: "not reported in / not reported out"
            # reads as two separate absences rather than one silent provider.
            counts = "not reported"
        else:
            counts = f"{_count(tally['input_tokens'])} in / {_count(tally['output_tokens'])} out"
        line = (
            f"  {role:<{width}}  {counts}  "
            f"[dim]({tally['calls']} call{'s' if tally['calls'] != 1 else ''}"
        )
        if tally["seconds"]:
            line += f", {tally['seconds']}s"
            # OPEN-40. `calls` and `seconds` were both here and the reader
            # was left to divide them, which is the number that says which
            # role to change -- run6's coder was 55% of every call in the
            # run. Derived here and never stored: `as_dict` is unchanged,
            # because two representations of one fact drift.
            #
            # `calls` is guarded rather than assumed non-zero. `_slot`
            # creates a row for `record_recall`, `record_tree` and
            # `record_retry` without recording a call, so a role can reach
            # this line at zero and a division would raise inside the
            # end-of-run panel -- reporting a finished run as failed over
            # bookkeeping, which C7.5 exists to prevent.
            if tally["calls"]:
                line += f", {tally['seconds'] / tally['calls']:.2f}s/call"
        if tally["compactions"]:
            plural = "s" if tally["compactions"] != 1 else ""
            line += f", {tally['compactions']} compaction{plural}"
        # Guarded exactly as compactions is, so a clean run's panel is
        # byte-identical to the one before OPEN-45 (§5.2). "retries" rather
        # than "retry"+plural: the two words differ by more than an "s".
        if tally["retries"]:
            line += f", {tally['retries']} {'retry' if tally['retries'] == 1 else 'retries'}"
        # OPEN-46. Guarded the same way, so a run whose budget always held
        # prints the panel it printed before this landed. The word shares
        # no prefix with "retry" on purpose: this is the count of calls the
        # provider never served, and a reader skimming the line must not
        # take it for the count of ones it eventually did.
        if tally["exhaustions"]:
            plural = "s" if tally["exhaustions"] != 1 else ""
            line += f", {tally['exhaustions']} exhaustion{plural}"
        lines.append(line + ")[/dim]")

    # The one thing in this panel that is NOT about a model (OPEN-53).
    # Every number above counts only time the process was running, so a
    # suspended machine makes them disagree with the user's stopwatch by
    # however long it slept -- silently, and by a factor of four on run10.
    # Guarded exactly as `compactions` and `retries` are, so a run that
    # never slept prints the panel it printed before this landed.
    suspended = usage.suspended_seconds(wall_now=time.time(), mono_now=time.monotonic())
    if suspended >= SUSPENDED_NOTICE_SECONDS:
        wall = time.time() - usage.started_wall
        lines.append(
            f"  [dim]suspended {suspended:.1f}s of {wall:.1f}s wall clock "
            f"(machine asleep; the seconds above exclude it)[/dim]"
        )

    return "Tokens:\n" + "\n".join(lines)
