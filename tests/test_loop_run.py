"""The outer loop: when the planner is consulted, and when the run stops."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import pytest
from rich.console import Console

from rudra.loop import engine
from rudra.loop.engine import LoopContext, Outcome, run_loop
from rudra.loop.ledger import Ledger, TaskStatus
from rudra.state.paths import rudra_paths
from rudra.verify.result import DENIED, FAILED, PASSED, Finding, StageResult, VerifyReport


@dataclass
class FakeAgentCfg:
    max_fix_attempts: int = 3
    verbose: bool = False


@dataclass
class FakeToolsCfg:
    test_timeout: int = 600


@dataclass
class FakeCfg:
    agent: FakeAgentCfg = field(default_factory=FakeAgentCfg)
    tools: FakeToolsCfg = field(default_factory=FakeToolsCfg)
    models: dict = field(default_factory=dict)


@dataclass
class FakeSubagents:
    gate: object = None
    session_id: str = "s1"


@pytest.fixture
def context(tmp_path):
    return LoopContext(
        subagents=FakeSubagents(),
        project_path=tmp_path,
        console=Console(quiet=True),
        cfg=FakeCfg(),
        paths=rudra_paths(tmp_path),
    )


class FakePlanner:
    """Records why it was consulted; adds whatever it was scripted to add.

    Since Step 10b the loop consults three stages, but only `breakdown`
    declares work -- clarify and architect record facts, which these tests
    do not model. So only breakdown consumes the script and appends to
    `reasons`, which keeps every existing assertion about *why* the
    planner was consulted meaning what it meant before. `stages` records
    the whole sequence for the tests that care about it.
    """

    def __init__(self, script=None):
        self.reasons: list[str] = []
        self.stages: list[str] = []
        self.feedback: list[str] = []
        self.script = list(script or [])

    async def __call__(
        self, ledger, request, *, stage="breakdown", reason="initial", task=None, feedback=""
    ):
        self.stages.append(stage)
        if stage != "breakdown":
            return
        self.reasons.append(reason)
        self.feedback.append(feedback)
        if self.script:
            for description in self.script.pop(0):
                ledger.add(description)


def _outcomes(*outcomes):
    remaining = list(outcomes)

    async def fake_run_task(task, ledger, *, context):
        outcome = remaining.pop(0) if remaining else Outcome.DONE
        task.status = {
            Outcome.DONE: TaskStatus.DONE,
            Outcome.BLOCKED: TaskStatus.BLOCKED,
            Outcome.STOP_RUN: TaskStatus.PENDING,
        }[outcome]
        task.attempts = 1
        return outcome

    return fake_run_task


async def _noop(context, ledger=None):
    return None


async def test_the_planner_is_consulted_first(monkeypatch, context):
    planner = FakePlanner([["a"]])
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", _noop)
    await run_loop("build it", context=context, planner=planner)
    assert planner.reasons[0] == "initial"


async def test_no_consult_after_an_ordinary_success(monkeypatch, context):
    # This is what bounds the design's model-call cost.
    planner = FakePlanner([["a", "b"], []])
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE, Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", _noop)
    await run_loop("build it", context=context, planner=planner)
    assert planner.reasons == ["initial", "ledger_empty"]


async def test_a_blocked_task_consults_the_planner(monkeypatch, context):
    planner = FakePlanner([["a"], [], []])
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.BLOCKED))
    monkeypatch.setattr(engine, "review_once", _noop)
    await run_loop("build it", context=context, planner=planner)
    assert "blocked" in planner.reasons


async def test_stop_run_ends_immediately_and_leaves_tasks_pending(monkeypatch, context):
    planner = FakePlanner([["a", "b", "c"]])
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.STOP_RUN))
    monkeypatch.setattr(engine, "review_once", _noop)
    result = await run_loop("build it", context=context, planner=planner)
    assert result.success is False
    assert planner.reasons == ["initial"], "no consult after a stop"


async def test_the_ledger_empty_consult_happens_once(monkeypatch, context):
    planner = FakePlanner([["a"], [], []])
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", _noop)
    await run_loop("build it", context=context, planner=planner)
    assert planner.reasons.count("ledger_empty") == 1


async def test_a_planner_that_adds_more_work_keeps_the_loop_going(monkeypatch, context):
    planner = FakePlanner([["a"], ["b"], []])
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE, Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", _noop)
    result = await run_loop("build it", context=context, planner=planner)
    assert result.iterations == 2


async def test_the_reviewer_runs_once_when_something_landed(monkeypatch, context):
    planner = FakePlanner([["a"], []])
    reviews: list[int] = []

    async def review(ctx, ledger=None):
        reviews.append(1)

    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", review)
    await run_loop("build it", context=context, planner=planner)
    assert len(reviews) == 1


async def test_the_reviewer_is_skipped_when_nothing_landed(monkeypatch, context):
    planner = FakePlanner([["a"], []])
    reviews: list[int] = []

    async def review(ctx, ledger=None):
        reviews.append(1)

    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.BLOCKED))
    monkeypatch.setattr(engine, "review_once", review)
    await run_loop("build it", context=context, planner=planner)
    assert reviews == []


async def test_the_ledger_is_written_to_disk(monkeypatch, context):
    planner = FakePlanner([["a"], []])
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", _noop)
    await run_loop("build it", context=context, planner=planner)
    assert context.paths.ledger_json.is_file()
    assert Ledger.load(context.paths.ledger_json).tasks


async def test_a_caller_supplied_ledger_is_the_one_used(monkeypatch, context):
    # The planner's tools are bound to one Ledger object; run_loop must use
    # that same object or the tasks it adds are invisible to the engine.
    shared = Ledger()
    planner = FakePlanner([["a"], []])
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", _noop)
    await run_loop("build it", context=context, planner=planner, ledger=shared)
    assert [task.description for task in shared.tasks] == ["a"]
    assert shared.tasks[0].status is TaskStatus.DONE


# --- Step 10b: three stages before any work ---


async def test_the_three_stages_run_in_order_before_any_task(monkeypatch, context):
    seen: list[tuple[str, str]] = []
    ran: list[str] = []

    async def planner(ledger, request, *, stage, reason="initial", task=None):
        seen.append((stage, reason))
        if stage == "breakdown" and reason == "initial":
            ledger.add("write it")

    async def fake_run_task(task, ledger, *, context):
        ran.append(task.id)
        task.status = TaskStatus.DONE
        return Outcome.DONE

    monkeypatch.setattr(engine, "run_task", fake_run_task)
    monkeypatch.setattr(engine, "review_once", _noop)

    await engine.run_loop("build it", context=context, planner=planner)

    assert seen[:3] == [
        ("clarify", "initial"),
        ("architect", "initial"),
        ("breakdown", "initial"),
    ]
    assert ran, "the work must still run after planning"


async def test_a_block_re_enters_breakdown_only(monkeypatch, context):
    seen: list[tuple[str, str]] = []

    async def planner(ledger, request, *, stage, reason="initial", task=None):
        seen.append((stage, reason))
        if stage == "breakdown" and reason == "initial":
            ledger.add("write it")

    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.BLOCKED))
    monkeypatch.setattr(engine, "review_once", _noop)

    await engine.run_loop("build it", context=context, planner=planner)

    after_planning = seen[3:]
    assert after_planning, "a block must consult the planner"
    assert all(stage == "breakdown" for stage, _ in after_planning)
    assert ("clarify", "blocked") not in seen
    assert ("architect", "blocked") not in seen


async def test_planning_runs_even_when_the_breakdown_declares_nothing(monkeypatch, context):
    """An empty plan is a real outcome, not a crash."""
    seen: list[tuple[str, str]] = []

    async def planner(ledger, request, *, stage, reason="initial", task=None):
        seen.append((stage, reason))

    monkeypatch.setattr(engine, "review_once", _noop)

    result = await engine.run_loop("build it", context=context, planner=planner)

    assert ("clarify", "initial") in seen
    assert result.success is False
    assert "0 requested" in result.message or "Tasks: 0" in result.message


# --------------------------------------------------------------------------
# OPEN-23: failures nothing owns
# --------------------------------------------------------------------------


async def test_an_empty_ledger_with_a_red_gate_asks_for_an_owner(monkeypatch, context):
    """Every task finished and the suite is still failing. Before OPEN-23 the
    loop asked "is anything missing?", which is a question about the PLAN --
    a planner reading a complete plan answers no, and the run ends green-ish
    with a red suite nobody was ever told about."""
    planner = FakePlanner([["a"], [], []])
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", _noop)
    context.failure_baseline = frozenset({"tests/test_cli.py:119"})

    await run_loop("build it", context=context, planner=planner)

    assert "stale_failures" in planner.reasons


async def test_the_unowned_failures_reach_the_planner_by_name(monkeypatch, context):
    planner = FakePlanner([["a"], [], []])
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", _noop)
    context.failure_baseline = frozenset({"tests/test_cli.py:138", "tests/test_cli.py:119"})

    await run_loop("build it", context=context, planner=planner)

    sent = planner.feedback[planner.reasons.index("stale_failures")]
    assert "tests/test_cli.py:119" in sent
    assert "tests/test_cli.py:138" in sent
    assert sent.index("119") < sent.index("138"), "sorted, so a diff of two runs is readable"


async def test_the_stale_failure_consult_happens_once(monkeypatch, context):
    """Bounded for the reason every other consult is (CR-C7). A planner that
    answers it with nothing must not be asked again forever."""
    planner = FakePlanner([["a"], [], [], []])
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", _noop)
    context.failure_baseline = frozenset({"tests/test_cli.py:119"})

    await run_loop("build it", context=context, planner=planner)

    assert planner.reasons.count("stale_failures") == 1


async def test_a_green_gate_asks_the_ordinary_empty_ledger_question(monkeypatch, context):
    """The new consult is for a red suite only. With nothing failing, the
    question that has always been asked is still the right one."""
    planner = FakePlanner([["a"], []])
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", _noop)

    await run_loop("build it", context=context, planner=planner)

    assert "stale_failures" not in planner.reasons
    assert "ledger_empty" in planner.reasons


async def test_work_added_by_the_stale_consult_is_actually_run(monkeypatch, context):
    """The consult sits at the empty-ledger branch rather than after the loop
    precisely so that a task it adds gets worked. Asking for an owner and
    then exiting would be theatre."""
    planner = FakePlanner([["a"], ["fix the CLI tests"], []])
    ran: list[str] = []

    async def fake_run_task(task, ledger, *, context):
        ran.append(task.description)
        task.status = TaskStatus.DONE
        task.attempts = 1
        return Outcome.DONE

    monkeypatch.setattr(engine, "run_task", fake_run_task)
    monkeypatch.setattr(engine, "review_once", _noop)
    context.failure_baseline = frozenset({"tests/test_cli.py:119"})

    await run_loop("build it", context=context, planner=planner)

    assert "fix the CLI tests" in ran


# --- OPEN-83: a provider error to the planner ends the run, by decision -------


class _DyingPlanner(FakePlanner):
    """A planner whose Nth breakdown consult meets a dead provider."""

    def __init__(self, script=None, *, die_on: str = "initial"):
        super().__init__(script)
        self.die_on = die_on

    async def __call__(self, ledger, request, *, stage="breakdown", reason="initial", **kwargs):
        if stage == "breakdown" and reason == self.die_on:
            from rudra.llm.retry import ProviderUnavailable

            class _Boom(Exception):
                status_code = 500

            raise ProviderUnavailable("the model provider", 1, _Boom(), progress="Files exist.")
        return await super().__call__(ledger, request, stage=stage, reason=reason, **kwargs)


async def test_a_provider_error_to_the_initial_planner_ends_the_run(monkeypatch, context):
    """OPEN-83, Option A, chosen by the owner 2026-09-02.

    The coder absorbs this exact error and refunds the attempt
    (engine.py run_task); the planner does not, and that asymmetry is
    decided rather than missing. Pinned so a future session cannot quietly
    wrap the `await` and call it a cleanup -- the alternative is written up
    in the OPEN-83 plan §5(b) and needs asking, not inferring.
    """
    from rudra.llm.retry import ProviderUnavailable

    planner = _DyingPlanner([["a"]], die_on="initial")
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", _noop)

    with pytest.raises(ProviderUnavailable):
        await run_loop("build it", context=context, planner=planner)


async def test_a_provider_error_to_a_re_consult_ends_the_run(monkeypatch, context):
    """The re-consult sites are unguarded too, which is the costly half.

    Run `689f0ea263be` died here with 26 tasks queued. Option A accepts
    that because the ledger is saved and `--continue` resumes it -- so the
    assertion below is not only that it raises, but that the work survives.
    """
    from rudra.llm.retry import ProviderUnavailable

    planner = _DyingPlanner([["a", "b"]], die_on="blocked")
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.BLOCKED))
    monkeypatch.setattr(engine, "review_once", _noop)

    with pytest.raises(ProviderUnavailable):
        await run_loop("build it", context=context, planner=planner)

    # The half that makes Option A survivable: `--continue` has something
    # to pick up, and main_agent only offers it when resumable() is truthy.
    saved = Ledger.load(context.paths.ledger_json)
    assert saved.resumable(), "the run is only recoverable if the ledger kept the pending work"


# --- OPEN-120 ---------------------------------------------------------------


async def test_work_syncs_the_project_env_before_the_first_task(monkeypatch, context):
    """Before any agent holding a shell runs."""
    order: list[str] = []

    def fake_ensure(project_path, **kwargs):
        order.append("sync")
        return "skipped"

    async def fake_run_task(task, ledger, *, context):
        order.append("task")
        task.status = TaskStatus.DONE
        task.attempts = 1
        return Outcome.DONE

    monkeypatch.setattr(engine, "ensure_project_env", fake_ensure)
    monkeypatch.setattr(engine, "run_task", fake_run_task)
    monkeypatch.setattr(engine, "review_once", _noop)
    await run_loop("build it", context=context, planner=FakePlanner([["a"]]))

    assert order[:2] == ["sync", "task"]


async def test_plan_alone_never_syncs_the_project_env(monkeypatch, context):
    """`--plan` shows the plan and writes nothing (loop/engine.py::plan)."""
    calls: list[str] = []
    monkeypatch.setattr(engine, "ensure_project_env", lambda *a, **k: calls.append("sync"))

    await engine.plan("build it", context=context, planner=FakePlanner([["a"]]))

    assert calls == []


# --------------------------------------------------------------------------
# OPEN-158: the blocked consult's task runs next, not last
# --------------------------------------------------------------------------


async def test_a_task_the_blocked_consult_adds_is_worked_next(monkeypatch, context):
    """Run 19cde7ef0661 ended at MAX_BLOCKED_CONSULTS with its fix (a pyproject
    making the package importable) queued behind the very tasks that blocked
    for want of it. The consult asks for a task that fixes the CAUSE; working
    it after everything the cause is starving defeats the asking."""
    ran: list[str] = []

    async def planner(ledger, request, *, stage, reason="initial", task=None, feedback=""):
        if stage != "breakdown":
            return
        if reason == "initial":
            for description in ("a", "b", "c"):
                ledger.add(description)
        elif reason == "blocked":
            ledger.add("fix the cause")

    async def fake_run_task(task, ledger, *, context):
        ran.append(task.id)
        task.status = TaskStatus.BLOCKED if task.id == "t1" else TaskStatus.DONE
        return Outcome.BLOCKED if task.id == "t1" else Outcome.DONE

    monkeypatch.setattr(engine, "run_task", fake_run_task)
    monkeypatch.setattr(engine, "review_once", _noop)

    await run_loop("build it", context=context, planner=planner)

    assert ran == ["t1", "t4", "t2", "t3"]


async def test_other_consults_still_append(monkeypatch, context):
    ran: list[str] = []
    consults = {"ledger_empty": 0}

    async def planner(ledger, request, *, stage, reason="initial", task=None, feedback=""):
        if stage != "breakdown":
            return
        if reason == "initial":
            ledger.add("a")
        elif reason == "ledger_empty" and consults["ledger_empty"] == 0:
            consults["ledger_empty"] += 1
            added = ledger.add("missing piece")
            assert added.unblocks == ""

    async def fake_run_task(task, ledger, *, context):
        ran.append(task.id)
        task.status = TaskStatus.DONE
        return Outcome.DONE

    monkeypatch.setattr(engine, "run_task", fake_run_task)
    monkeypatch.setattr(engine, "review_once", _noop)

    await run_loop("build it", context=context, planner=planner)

    assert ran == ["t1", "t2"]


# --------------------------------------------------------------------------
# OPEN-259 D1: a task a consult adds is told which failures it was added to fix
# --------------------------------------------------------------------------


async def _fixes_after_a_block(
    monkeypatch, context, *, began_with, left, added=("fix it",)
) -> list[tuple[str, ...]]:
    """Run t1 to BLOCKED, let the blocked consult add `added`, and report the
    `fixes` each added task carried when it was worked."""
    seen: list[tuple[str, ...]] = []

    async def planner(ledger, request, *, stage, reason="initial", task=None, feedback=""):
        if stage != "breakdown":
            return
        if reason == "initial":
            ledger.add("a")
        elif reason == "blocked":
            for description in added:
                ledger.add(description)

    async def fake_run_task(task, ledger, *, context):
        if task.id == "t1":
            task.start_failures = began_with
            context.failure_baseline = frozenset(left)
            task.status = TaskStatus.BLOCKED
            return Outcome.BLOCKED
        seen.append(task.fixes)
        task.status = TaskStatus.DONE
        return Outcome.DONE

    monkeypatch.setattr(engine, "run_task", fake_run_task)
    monkeypatch.setattr(engine, "review_once", _noop)

    await run_loop("build it", context=context, planner=planner)
    return seen


async def test_the_blocked_consult_s_task_is_given_the_blocked_task_s_own_failures(
    monkeypatch, context
):
    seen = await _fixes_after_a_block(
        monkeypatch, context, began_with=("old.py:1",), left={"old.py:1", "own.py:2"}
    )

    assert seen == [("own.py:2",)]


async def test_a_block_with_no_gate_gives_its_recovery_task_no_fixes(monkeypatch, context):
    """The upgrade guard and the window refusal block without running a gate, so
    the baseline is still what the task began with."""
    seen = await _fixes_after_a_block(
        monkeypatch, context, began_with=("old.py:1",), left={"old.py:1"}
    )

    assert seen == [()]


async def test_two_recovery_tasks_from_one_consult_share_the_fixes(monkeypatch, context):
    """A fix split over two tasks: the first answers for all of it, a cost the
    owner accepted (OPEN-259 D1)."""
    seen = await _fixes_after_a_block(
        monkeypatch,
        context,
        began_with=("old.py:1",),
        left={"old.py:1", "own.py:2"},
        added=("fix one half", "fix the other"),
    )

    assert seen == [("own.py:2",), ("own.py:2",)]


async def test_the_stale_consult_s_task_is_given_the_failures_it_was_shown(monkeypatch, context):
    seen: dict[str, tuple[str, ...]] = {}

    async def planner(ledger, request, *, stage, reason="initial", task=None, feedback=""):
        if stage != "breakdown":
            return
        if reason == "initial":
            ledger.add("a")
        elif reason == "stale_failures":
            ledger.add("fix the tests")

    async def fake_run_task(task, ledger, *, context):
        seen[task.description] = task.fixes
        task.status = TaskStatus.DONE
        return Outcome.DONE

    monkeypatch.setattr(engine, "run_task", fake_run_task)
    monkeypatch.setattr(engine, "review_once", _noop)
    context.failure_baseline = frozenset({"tests/test_x.py:4"})

    await run_loop("build it", context=context, planner=planner)

    assert seen == {"a": (), "fix the tests": ("tests/test_x.py:4",)}


# --------------------------------------------------------------------------
# OPEN-259 D3: a blocked task is re-checked once its recovery task passes
# --------------------------------------------------------------------------

_T1_NOTE = "t1 blocked: the same failure twice"


def _green():
    return VerifyReport.from_stages(
        [
            StageResult(name="syntax", outcome=PASSED, blocking=True),
            StageResult(name="test", outcome=PASSED, blocking=True),
        ]
    )


def _red(*findings):
    return VerifyReport.from_stages(
        [StageResult(name="test", outcome=FAILED, blocking=True, findings=findings)]
    )


def _escalating():
    return VerifyReport.from_stages(
        [StageResult(name="test", outcome=DENIED, blocking=True, escalate=True)]
    )


def _gates(monkeypatch, *reports):
    """The re-check's gate: each run returns the next report, and one more run
    than there are reports raises, so a test also pins how many ran."""
    remaining = list(reports)
    monkeypatch.setattr(engine, "verify_project", lambda *a, **k: remaining.pop(0))


def _recovery_planner(adds):
    """Adds "a" at the first breakdown, then `adds[<blocked id>]` at each
    blocked consult -- inside `ledger.unblocking`, so each carries `unblocks`."""

    async def planner(ledger, request, *, stage, reason="initial", task=None, feedback=""):
        if stage != "breakdown":
            return
        if reason == "initial":
            ledger.add("a")
        elif reason == "blocked":
            for description in adds.get(task.id, ()):
                ledger.add(description)

    return planner


def _scripted(blocked=()):
    """A run_task that blocks the ids in `blocked` and finishes every other."""

    async def fake_run_task(task, ledger, *, context):
        task.attempts = 1
        if task.id in blocked:
            task.status = TaskStatus.BLOCKED
            task.note = f"{task.id} blocked: the same failure twice"
            return Outcome.BLOCKED
        task.status = TaskStatus.DONE
        task.note = f"{task.id} did its own work"
        return Outcome.DONE

    return fake_run_task


async def _flaky_block(task, ledger, *, context):
    """Blocks every task on a gate laya reads as flaky (RERUN_GATE)."""
    task.attempts = 1
    task.status = TaskStatus.BLOCKED
    task.note = f"{task.id} blocked: connection reset"
    task.block_gate_output = "ConnectionError: reset"
    return Outcome.BLOCKED


def _spy_rechecks(monkeypatch):
    """Record every re-check as (task, trigger), in order, and run the real one."""
    order: list[tuple[str, str]] = []
    real = engine.recheck_blocked

    async def spy(task, context, *, trigger):
        order.append((task.id, trigger))
        return await real(task, context, trigger=trigger)

    monkeypatch.setattr(engine, "recheck_blocked", spy)
    return order


async def test_a_recovered_run_ends_a_success(monkeypatch, context):
    """D3: the recovery task's DONE re-runs t1's gate, and a pass makes t1 DONE,
    so the run can succeed (wording (d): the headline counts are unchanged)."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _green())
    ledger = Ledger()

    result = await run_loop(
        "build it",
        context=context,
        planner=_recovery_planner({"t1": ["fix the cause"]}),
        ledger=ledger,
    )

    assert ledger.get("t2").unblocks == "t1"
    assert ledger.get("t1").status is TaskStatus.DONE
    assert result.success is True
    assert result.message == "Tasks: 2 requested · 2 done · 0 blocked · 0 dropped"
    # Saved after the re-check: nothing later in this run saves the ledger.
    assert Ledger.load(context.paths.ledger_json).get("t1").rechecks == ("after t2: passed",)


async def test_a_failed_recheck_leaves_the_run_failed(monkeypatch, context):
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _red(Finding("a.py", 3, "bad")))
    ledger = Ledger()

    result = await run_loop(
        "build it",
        context=context,
        planner=_recovery_planner({"t1": ["fix the cause"]}),
        ledger=ledger,
    )

    t1 = ledger.get("t1")
    assert t1.status is TaskStatus.BLOCKED
    assert t1.note == _T1_NOTE, "wording (c): a failed re-check leaves the note as it was"
    assert result.success is False
    assert len(t1.rechecks) == 1


async def test_two_recovery_tasks_recheck_after_each(monkeypatch, context):
    """A fix split over two tasks: the first one's DONE re-checks t1 and fails,
    the second one's re-checks it again and passes."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _red(Finding("a.py", 3, "bad")), _green())
    ledger = Ledger()

    await run_loop(
        "build it",
        context=context,
        planner=_recovery_planner({"t1": ["fix one half", "fix the other"]}),
        ledger=ledger,
    )

    t1 = ledger.get("t1")
    assert len(t1.rechecks) == 2
    assert t1.rechecks == ("after t2: still failing: a.py:3", "after t3: passed")
    assert t1.status is TaskStatus.DONE


async def test_a_task_already_recovered_is_not_rechecked_again(monkeypatch, context):
    """The walk stops at an `unblocks` that names a task no longer BLOCKED: one
    gate here, and `_gates` raises on a second."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _green())
    ledger = Ledger()

    await run_loop(
        "build it",
        context=context,
        planner=_recovery_planner({"t1": ["fix one half", "fix the other"]}),
        ledger=ledger,
    )

    assert ledger.get("t3").status is TaskStatus.DONE
    assert ledger.get("t1").rechecks == ("after t2: passed",)


async def test_a_recovered_recovery_task_rechecks_its_own_blocked_task(monkeypatch, context):
    """Call 12: t3 makes t2 DONE by re-check, so t2 is "a recovery task that
    passes" and t1 is re-checked in turn, after t2."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1", "t2"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _green(), _green())
    order = _spy_rechecks(monkeypatch)
    ledger = Ledger()

    await run_loop(
        "build it",
        context=context,
        planner=_recovery_planner({"t1": ["fix t1"], "t2": ["fix t2"]}),
        ledger=ledger,
    )

    assert ledger.get("t3").unblocks == "t2"
    assert order == [("t2", "t3"), ("t1", "t2")]
    assert ledger.get("t2").status is TaskStatus.DONE
    assert ledger.get("t1").status is TaskStatus.DONE
    assert ledger.get("t1").rechecks == ("after t2: passed",)


async def test_a_failed_recheck_ends_the_chain(monkeypatch, context):
    """Call 12 only climbs on a pass: t2 still fails, so t1 is not re-checked."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1", "t2"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _red(Finding("a.py", 3, "bad")))
    ledger = Ledger()

    await run_loop(
        "build it",
        context=context,
        planner=_recovery_planner({"t1": ["fix t1"], "t2": ["fix t2"]}),
        ledger=ledger,
    )

    assert ledger.get("t2").status is TaskStatus.BLOCKED
    assert ledger.get("t2").rechecks == ("after t3: still failing: a.py:3",)
    assert ledger.get("t1").status is TaskStatus.BLOCKED
    assert ledger.get("t1").rechecks == ()


async def test_an_escalating_recheck_does_not_stop_the_run(monkeypatch, context):
    """Call 8: the task stays BLOCKED and the next pending task is still worked."""
    ran: list[str] = []
    inner = _scripted(blocked={"t1"})

    async def fake_run_task(task, ledger, *, context):
        ran.append(task.id)
        return await inner(task, ledger, context=context)

    async def planner(ledger, request, *, stage, reason="initial", task=None, feedback=""):
        if stage != "breakdown":
            return
        if reason == "initial":
            ledger.add("a")
            ledger.add("b")
        elif reason == "blocked":
            ledger.add("fix the cause")

    monkeypatch.setattr(engine, "run_task", fake_run_task)
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _escalating())
    ledger = Ledger()

    await run_loop("build it", context=context, planner=planner, ledger=ledger)

    assert ran == ["t1", "t3", "t2"]
    assert ledger.get("t1").status is TaskStatus.BLOCKED
    assert ledger.get("t1").rechecks == ("after t3: escalated",)
    assert ledger.get("t2").status is TaskStatus.DONE


async def test_a_cancel_during_the_recheck_changes_neither_task(monkeypatch, context):
    """Call 13: not "cancelled by the user" over t2's note, which is what the
    handler around `run_task` would write if the re-check ran inside it."""
    reviews: list[int] = []

    async def review(ctx, ledger=None):
        reviews.append(1)

    async def cancelled_gate(task, context):
        raise asyncio.CancelledError

    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1"}))
    monkeypatch.setattr(engine, "review_once", review)
    monkeypatch.setattr(engine, "_verify", cancelled_gate)
    ledger = Ledger()

    result = await run_loop(
        "build it",
        context=context,
        planner=_recovery_planner({"t1": ["fix the cause"]}),
        ledger=ledger,
    )

    t1, t2 = ledger.get("t1"), ledger.get("t2")
    assert t1.status is TaskStatus.BLOCKED
    assert t1.note == _T1_NOTE
    assert t1.rechecks == ()
    assert t2.status is TaskStatus.DONE
    assert t2.note == "t2 did its own work"
    assert result.message.startswith("Cancelled")
    assert result.success is False
    assert reviews == [], "a cancel skips the review"
    saved = Ledger.load(context.paths.ledger_json)
    assert saved.get("t1").status is TaskStatus.BLOCKED
    assert saved.get("t2").note == "t2 did its own work"


async def test_a_cancel_up_the_chain_keeps_the_recheck_before_it(monkeypatch, context):
    """The ledger is saved after each re-check, so a Ctrl-C during t1's keeps
    t2's pass on disk, and leaves t1 as it was (call 13)."""
    gates = [_green()]

    async def gate_then_cancel(task, context):
        if not gates:
            raise asyncio.CancelledError
        return gates.pop(0)

    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1", "t2"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    monkeypatch.setattr(engine, "_verify", gate_then_cancel)
    ledger = Ledger()

    result = await run_loop(
        "build it",
        context=context,
        planner=_recovery_planner({"t1": ["fix t1"], "t2": ["fix t2"]}),
        ledger=ledger,
    )

    assert result.message.startswith("Cancelled")
    saved = Ledger.load(context.paths.ledger_json)
    assert saved.get("t2").status is TaskStatus.DONE
    assert saved.get("t2").rechecks == ("after t3: passed",)
    assert saved.get("t1").status is TaskStatus.BLOCKED
    assert saved.get("t1").note == _T1_NOTE
    assert saved.get("t1").rechecks == ()


async def test_an_ordinary_done_task_triggers_no_recheck(monkeypatch, context):
    calls: list[str] = []

    async def recheck(task, context, *, trigger):
        calls.append(task.id)
        return True

    monkeypatch.setattr(engine, "recheck_blocked", recheck)
    monkeypatch.setattr(engine, "run_task", _scripted())
    monkeypatch.setattr(engine, "review_once", _noop)

    result = await run_loop("build it", context=context, planner=_recovery_planner({}))

    assert calls == []
    assert result.success is True


async def test_a_resumed_recheck_uses_the_saved_start_failures(monkeypatch, context):
    """`--continue` starts with no baseline, so t1 is judged by the
    `start_failures` its ledger kept: `old.py:1` was failing before it began."""
    ledger = Ledger()
    blocked = ledger.add("a")
    blocked.status = TaskStatus.BLOCKED
    blocked.note = _T1_NOTE
    blocked.start_failures = ("old.py:1",)
    with ledger.unblocking("t1"):
        ledger.add("fix the cause")
    ledger.save(context.paths.ledger_json, request="build it")
    resumed = Ledger.load(context.paths.ledger_json)
    assert resumed.get("t1").start_failures == ("old.py:1",)
    assert resumed.get("t2").unblocks == "t1"
    assert context.failure_baseline == frozenset()
    monkeypatch.setattr(engine, "run_task", _scripted())
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _red(Finding("old.py", 1, "old")))

    await engine.work("build it", context=context, planner=_recovery_planner({}), ledger=resumed)

    assert resumed.get("t1").status is TaskStatus.DONE
    assert resumed.get("t1").rechecks == ("after t2: passed except for inherited: old.py:1",)


async def test_a_task_laya_recovers_rechecks_the_task_it_unblocks(monkeypatch, context):
    """laya's re-run makes t2 DONE inside `recover_or_consult`, which also makes
    it "a recovery task that passes" (call 12), so t1 is re-checked after it."""
    from tests.decide.test_recovery_wiring import _choice, _FakeEngine

    ledger = Ledger()
    first = ledger.add("a")
    first.status = TaskStatus.BLOCKED
    first.note = _T1_NOTE
    with ledger.unblocking("t1"):
        ledger.add("fix the cause")
    context.decide = _FakeEngine(_choice("flaky_or_environment"))
    reasons: list[str] = []

    async def planner(ledger, request, *, stage, reason, task=None, feedback=""):
        reasons.append(reason)

    monkeypatch.setattr(engine, "run_task", _flaky_block)
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _green(), _green())
    order = _spy_rechecks(monkeypatch)

    await engine.work("build it", context=context, planner=planner, ledger=ledger)

    assert order == [("t2", engine.LAYA_RERUN), ("t1", "t2")]
    assert ledger.get("t2").status is TaskStatus.DONE
    assert ledger.get("t1").status is TaskStatus.DONE
    assert ledger.get("t1").rechecks == ("after t2: passed",)
    assert "blocked" not in reasons, "laya's recovery skipped the planner"


async def test_a_cancel_during_the_recheck_after_laya_s_recovery_is_a_cancel(monkeypatch, context):
    """Call 13 on the second route: laya's re-run makes t2 DONE, then a Ctrl-C
    during t1's re-check leaves both as they were and ends the run as a cancel."""
    from tests.decide.test_recovery_wiring import _choice, _FakeEngine

    ledger = Ledger()
    first = ledger.add("a")
    first.status = TaskStatus.BLOCKED
    first.note = _T1_NOTE
    with ledger.unblocking("t1"):
        ledger.add("fix the cause")
    context.decide = _FakeEngine(_choice("flaky_or_environment"))
    gates = [_green()]

    async def gate_then_cancel(task, context):
        if not gates:
            raise asyncio.CancelledError
        return gates.pop(0)

    async def planner(ledger, request, *, stage, reason, task=None, feedback=""):
        return None

    monkeypatch.setattr(engine, "run_task", _flaky_block)
    monkeypatch.setattr(engine, "review_once", _noop)
    monkeypatch.setattr(engine, "_verify", gate_then_cancel)

    result = await engine.work("build it", context=context, planner=planner, ledger=ledger)

    assert result.message.startswith("Cancelled")
    t1, t2 = ledger.get("t1"), ledger.get("t2")
    assert t2.status is TaskStatus.DONE
    assert t2.note == "recovered: the gate passed on re-run (transient/environment failure)"
    assert t1.status is TaskStatus.BLOCKED
    assert t1.note == _T1_NOTE
    assert t1.rechecks == ()


async def test_a_cancel_during_laya_s_own_recheck_escapes_work_unchanged(monkeypatch, context):
    """The other route: a Ctrl-C during laya's re-run inside
    `recover_or_consult` is not caught by work(). It reaches the CLI, which ends
    the run as a cancel (tests/test_cli_cancel.py). The task is unchanged,
    because `recheck_blocked` awaits the gate before changing anything."""
    from tests.decide.test_recovery_wiring import _choice, _FakeEngine

    ledger = Ledger()
    ledger.add("a")
    ledger.add("b")
    context.decide = _FakeEngine(_choice("flaky_or_environment"))

    async def cancelled_gate(task, context):
        raise asyncio.CancelledError

    async def planner(ledger, request, *, stage, reason, task=None, feedback=""):
        return None

    monkeypatch.setattr(engine, "run_task", _flaky_block)
    monkeypatch.setattr(engine, "review_once", _noop)
    monkeypatch.setattr(engine, "_verify", cancelled_gate)

    with pytest.raises(asyncio.CancelledError):
        await engine.work("build it", context=context, planner=planner, ledger=ledger)

    t1 = ledger.get("t1")
    assert t1.status is TaskStatus.BLOCKED
    assert t1.note == "t1 blocked: connection reset"
    assert t1.rechecks == ()
    assert all("cancelled by the user" not in task.note for task in ledger.tasks)
    saved = Ledger.load(context.paths.ledger_json).get("t1")
    assert (saved.status, saved.note, saved.rechecks) == (
        TaskStatus.BLOCKED,
        "t1 blocked: connection reset",
        (),
    )


async def test_laya_s_recheck_is_on_disk_before_the_next_consult(monkeypatch, context):
    """CLAUDE.md §8a shape 2: laya's re-run appends to `rechecks` inside
    `recover_or_consult`, and `work()` saves the ledger as soon as it returns."""
    from tests.decide.test_recovery_wiring import _choice, _FakeEngine

    ledger = Ledger()
    ledger.add("a")
    context.decide = _FakeEngine(_choice("flaky_or_environment"))
    on_disk: list[tuple[str, tuple[str, ...]]] = []

    async def planner(ledger, request, *, stage, reason, task=None, feedback=""):
        saved = Ledger.load(context.paths.ledger_json)
        on_disk.append((reason, saved.get("t1").rechecks))

    monkeypatch.setattr(engine, "run_task", _flaky_block)
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _green())

    await engine.work("build it", context=context, planner=planner, ledger=ledger)

    assert ledger.get("t1").status is TaskStatus.DONE
    assert on_disk == [("ledger_empty", ("after laya's re-run: passed",))]


async def test_a_failed_laya_recheck_is_on_disk_before_the_blocked_consult(monkeypatch, context):
    """OPEN-294: a failed re-check goes straight on to the planner, inside
    `recover_or_consult`. A Ctrl-C or kill during that consult must not lose the
    `rechecks` line that `run.rechecks` already counted (CLAUDE.md §8a shape 2)."""
    from tests.decide.test_recovery_wiring import _choice, _FakeEngine

    ledger = Ledger()
    ledger.add("a")
    context.decide = _FakeEngine(_choice("flaky_or_environment"))
    on_disk: list[tuple[str, ...]] = []

    async def planner(ledger, request, *, stage, reason, task=None, feedback=""):
        if reason == "blocked":
            on_disk.append(Ledger.load(context.paths.ledger_json).get("t1").rechecks)

    monkeypatch.setattr(engine, "run_task", _flaky_block)
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _red(Finding("a.py", 3, "reset")))

    await engine.work("build it", context=context, planner=planner, ledger=ledger)

    assert on_disk == [("after laya's re-run: still failing: a.py:3",)]


async def test_a_ledger_that_cannot_be_saved_does_not_stop_the_blocked_consult(
    monkeypatch, context
):
    """CLAUDE.md §8a: bookkeeping never ends a run. The save before the consult
    swallows its own failure."""
    from tests.decide.test_recovery_wiring import _choice, _FakeEngine

    ledger = Ledger()
    task = ledger.add("a")
    await _flaky_block(task, ledger, context=context)
    context.decide = _FakeEngine(_choice("flaky_or_environment"))
    reasons: list[str] = []

    async def planner(ledger, request, *, stage, reason, task=None, feedback=""):
        reasons.append(reason)

    def full_disk(self, path, request=None):
        raise OSError("no space left on device")

    monkeypatch.setattr(Ledger, "save", full_disk)
    _gates(monkeypatch, _red())

    await engine.recover_or_consult(
        task, ledger, "build it", context=context, planner=planner, can_rerun=True
    )

    assert reasons == ["blocked"]


# --------------------------------------------------------------------------
# OPEN-296: a task the stale-failures consult adds re-checks every BLOCKED task
# --------------------------------------------------------------------------

_STALE = frozenset({"tests/test_x.py:4"})


def _stale_planner(*, initial=("a",), blocked=None, stale=("fix the stale failures",)):
    """Adds `initial` at the first breakdown, `blocked[<blocked id>]` at each
    blocked consult (inside `ledger.unblocking`, so each carries `unblocks`), and
    `stale` at the stale-failures consult (inside `ledger.fixing` alone, so each
    carries `fixes` and no `unblocks`). Adds nothing at any other consult."""
    blocked = blocked or {}

    async def planner(ledger, request, *, stage, reason="initial", task=None, feedback=""):
        if stage != "breakdown":
            return
        if reason == "initial":
            for description in initial:
                ledger.add(description)
        elif reason == "blocked":
            for description in blocked.get(task.id, ()):
                ledger.add(description)
        elif reason == "stale_failures":
            for description in stale:
                ledger.add(description)

    return planner


async def test_a_task_the_stale_consult_adds_rechecks_the_blocked_task(monkeypatch, context):
    """OPEN-296, 1c's shape: t1's blocked consult adds nothing, the
    stale-failures consult adds t2, and t2's DONE re-checks t1 with the same
    `recheck_blocked` and the approved note, so the run succeeds."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _green())
    context.failure_baseline = _STALE
    ledger = Ledger()

    result = await run_loop("build it", context=context, planner=_stale_planner(), ledger=ledger)

    t1, t2 = ledger.get("t1"), ledger.get("t2")
    assert t2.fixes == tuple(sorted(_STALE))
    assert t2.unblocks == ""
    assert t2.status is TaskStatus.DONE
    assert t1.status is TaskStatus.DONE
    assert t1.rechecks == ("after t2: passed",)
    assert t1.note.startswith("recovered by t2: its own gate now passes.")
    assert result.success is True
    # Saved after the re-check: nothing later in this run saves the ledger.
    assert Ledger.load(context.paths.ledger_json).get("t1").rechecks == ("after t2: passed",)


async def test_the_stale_consult_s_task_rechecks_every_blocked_task_in_order(monkeypatch, context):
    """Call 2: every task still BLOCKED, in ledger order, one gate each (`_gates`
    raises on a third). A failed re-check leaves its note as it was."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1", "t2"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _green(), _red(Finding("a.py", 3, "bad")))
    order = _spy_rechecks(monkeypatch)
    context.failure_baseline = _STALE
    ledger = Ledger()

    result = await run_loop(
        "build it", context=context, planner=_stale_planner(initial=("a", "b")), ledger=ledger
    )

    assert order == [("t1", "t3"), ("t2", "t3")]
    t1, t2 = ledger.get("t1"), ledger.get("t2")
    assert t1.status is TaskStatus.DONE
    assert t2.status is TaskStatus.BLOCKED
    assert t2.rechecks == ("after t3: still failing: a.py:3",)
    assert t2.note == "t2 blocked: the same failure twice"
    assert result.success is False


async def test_an_escalating_recheck_in_the_sweep_does_not_stop_the_run(monkeypatch, context):
    """Call 8 on the sweep: t1's escalated re-check leaves it BLOCKED, the sweep
    moves on to t2, and the next pending task, t4, is still worked. t4 is a
    stale-consult task too, so it sweeps again, over t1 alone: t2 is DONE."""
    ran: list[str] = []
    inner = _scripted(blocked={"t1", "t2"})

    async def fake_run_task(task, ledger, *, context):
        ran.append(task.id)
        return await inner(task, ledger, context=context)

    monkeypatch.setattr(engine, "run_task", fake_run_task)
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _escalating(), _green(), _green())
    order = _spy_rechecks(monkeypatch)
    context.failure_baseline = _STALE
    ledger = Ledger()

    result = await run_loop(
        "build it",
        context=context,
        planner=_stale_planner(initial=("a", "b"), stale=("fix one half", "fix the other")),
        ledger=ledger,
    )

    assert ran == ["t1", "t2", "t3", "t4"]
    assert order == [("t1", "t3"), ("t2", "t3"), ("t1", "t4")]
    assert ledger.get("t1").rechecks == ("after t3: escalated", "after t4: passed")
    assert ledger.get("t1").status is TaskStatus.DONE
    assert ledger.get("t2").status is TaskStatus.DONE
    assert result.success is True


async def test_a_task_the_sweep_already_judged_is_not_rechecked_again(monkeypatch, context):
    """Calls 3 and 12, and one re-check per task per call: the sweep re-checks t1
    and t2 in ledger order. t1 still fails and the sweep moves on. t2, t1's
    recovery task, passes, so it walks on to t1, which this sweep already judged:
    nothing has changed since, so it is skipped. Two gates: `_gates` raises on a
    third."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1", "t2"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _red(Finding("a.py", 3, "bad")), _green())
    order = _spy_rechecks(monkeypatch)
    context.failure_baseline = _STALE
    ledger = Ledger()

    result = await run_loop(
        "build it",
        context=context,
        planner=_stale_planner(blocked={"t1": ["fix t1"]}),
        ledger=ledger,
    )

    # Ledger.add inserts t2 ahead of the first PENDING task (none), and appends
    # t3, which no `unblocking` surrounds.
    assert [task.id for task in ledger.tasks] == ["t1", "t2", "t3"]
    assert ledger.get("t2").unblocks == "t1"
    assert ledger.get("t3").unblocks == ""
    assert order == [("t1", "t3"), ("t2", "t3")]
    assert ledger.get("t2").status is TaskStatus.DONE
    assert ledger.get("t2").rechecks == ("after t3: passed",)
    assert ledger.get("t1").status is TaskStatus.BLOCKED
    assert ledger.get("t1").rechecks == ("after t3: still failing: a.py:3",)
    assert ledger.get("t1").note == _T1_NOTE
    assert result.success is False


async def test_a_stale_task_the_sweep_made_done_skips_what_it_judged(monkeypatch, context):
    """Call 4, and one re-check per task per call: the stale consult adds t2 and
    t3. t2 blocks, t3 passes and sweeps: t1 still fails, t2 passes. t2 is then a
    stale-consult task a re-check made DONE, so it sweeps too, and skips t1,
    which this call already judged. Two gates: `_gates` raises on a third."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1", "t2"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _red(Finding("a.py", 3, "bad")), _green())
    order = _spy_rechecks(monkeypatch)
    context.failure_baseline = _STALE
    ledger = Ledger()

    result = await run_loop(
        "build it",
        context=context,
        planner=_stale_planner(stale=("fix one half", "fix the other")),
        ledger=ledger,
    )

    # Neither stale task is added inside `unblocking`, so both are appended.
    assert [task.id for task in ledger.tasks] == ["t1", "t2", "t3"]
    for stale in ("t2", "t3"):
        assert (ledger.get(stale).fixes, ledger.get(stale).unblocks) == (
            tuple(sorted(_STALE)),
            "",
        )
    assert order == [("t1", "t3"), ("t2", "t3")]
    assert ledger.get("t2").status is TaskStatus.DONE
    assert ledger.get("t1").status is TaskStatus.BLOCKED
    assert ledger.get("t1").rechecks == ("after t3: still failing: a.py:3",)
    assert ledger.get("t1").note == _T1_NOTE
    assert result.success is False


async def test_a_recovery_task_with_unblocks_does_not_sweep(monkeypatch, context):
    """Call 5: t3 carries `fixes` too (the blocked consult adds inside
    `ledger.fixing`), but it has `unblocks`, so it walks only its own chain and
    t2, BLOCKED beside it, is not re-checked. One gate: `_gates` raises on a
    second."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1", "t2"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _green())
    order = _spy_rechecks(monkeypatch)
    context.failure_baseline = _STALE
    ledger = Ledger()

    await run_loop(
        "build it",
        context=context,
        planner=_stale_planner(blocked={"t1": ["fix one half", "fix the other"]}),
        ledger=ledger,
    )

    t3 = ledger.get("t3")
    assert t3.unblocks == "t1"
    assert t3.fixes == tuple(sorted(_STALE))
    assert order == [("t1", "t3")]
    assert ledger.get("t1").status is TaskStatus.DONE
    assert ledger.get("t2").status is TaskStatus.BLOCKED
    assert ledger.get("t2").rechecks == ()


async def test_a_cancel_during_the_sweep_changes_no_task(monkeypatch, context):
    """Call 13 on the sweep: a Ctrl-C during t1's re-check writes "cancelled by
    the user" over neither task and ends the run as a cancel."""

    async def cancelled_gate(task, context):
        raise asyncio.CancelledError

    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    monkeypatch.setattr(engine, "_verify", cancelled_gate)
    context.failure_baseline = _STALE
    ledger = Ledger()

    result = await run_loop("build it", context=context, planner=_stale_planner(), ledger=ledger)

    t1, t2 = ledger.get("t1"), ledger.get("t2")
    assert (t2.fixes, t2.unblocks) == (tuple(sorted(_STALE)), "")
    assert t1.status is TaskStatus.BLOCKED
    assert t1.note == _T1_NOTE
    assert t1.rechecks == ()
    assert t2.status is TaskStatus.DONE
    assert t2.note == "t2 did its own work"
    assert result.message.startswith("Cancelled")
    saved = Ledger.load(context.paths.ledger_json)
    assert saved.get("t1").status is TaskStatus.BLOCKED
    assert saved.get("t1").rechecks == ()
    assert saved.get("t2").note == "t2 did its own work"


async def test_a_resumed_stale_task_sweeps(monkeypatch, context):
    """`--continue`: the stale-consult task's shape (`fixes`, no `unblocks`) is
    read back from ledger.json, so it sweeps in a fresh process too, and t1 is
    judged by the `start_failures` its ledger kept."""
    ledger = Ledger()
    blocked = ledger.add("a")
    blocked.status = TaskStatus.BLOCKED
    blocked.note = _T1_NOTE
    blocked.start_failures = ("old.py:1",)
    with ledger.fixing({"old.py:1"}):
        ledger.add("fix the stale failures")
    ledger.save(context.paths.ledger_json, request="build it")
    resumed = Ledger.load(context.paths.ledger_json)
    assert resumed.get("t2").fixes == ("old.py:1",)
    assert resumed.get("t2").unblocks == ""
    assert resumed.get("t2").status is TaskStatus.PENDING
    assert context.failure_baseline == frozenset()
    monkeypatch.setattr(engine, "run_task", _scripted())
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _red(Finding("old.py", 1, "old")))

    await engine.work("build it", context=context, planner=_recovery_planner({}), ledger=resumed)

    assert resumed.get("t1").status is TaskStatus.DONE
    assert resumed.get("t1").rechecks == ("after t2: passed except for inherited: old.py:1",)


async def test_a_stale_task_done_by_a_recheck_sweeps_too(monkeypatch, context):
    """Call 4: t2, the stale-consult task, blocks; its recovery task t3 passes and
    re-checks it; t2 passes, so it is a task the stale-failures consult added
    that went DONE, and it re-checks every task still BLOCKED: t1."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1", "t2"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _green(), _green())
    order = _spy_rechecks(monkeypatch)
    context.failure_baseline = _STALE
    ledger = Ledger()

    result = await run_loop(
        "build it",
        context=context,
        planner=_stale_planner(blocked={"t2": ["fix t2"]}),
        ledger=ledger,
    )

    assert (ledger.get("t2").fixes, ledger.get("t2").unblocks) == (tuple(sorted(_STALE)), "")
    assert ledger.get("t3").unblocks == "t2"
    assert order == [("t2", "t3"), ("t1", "t2")]
    assert ledger.get("t2").status is TaskStatus.DONE
    assert ledger.get("t1").status is TaskStatus.DONE
    assert ledger.get("t1").rechecks == ("after t2: passed",)
    assert ledger.get("t1").note.startswith("recovered by t2: its own gate now passes.")
    assert result.success is True


async def test_a_stale_task_laya_recovers_rechecks_every_blocked_task(monkeypatch, context):
    """The second call site in work(): laya's re-run makes t2, a stale-consult
    task, DONE inside `recover_or_consult`, so it re-checks every task still
    BLOCKED (OPEN-296), as a recovery task laya makes DONE walks its chain."""
    from tests.decide.test_recovery_wiring import _choice, _FakeEngine

    ledger = Ledger()
    first = ledger.add("a")
    first.status = TaskStatus.BLOCKED
    first.note = _T1_NOTE
    with ledger.fixing(_STALE):
        ledger.add("fix the stale failures")
    context.decide = _FakeEngine(_choice("flaky_or_environment"))
    reasons: list[str] = []

    async def planner(ledger, request, *, stage, reason, task=None, feedback=""):
        reasons.append(reason)

    monkeypatch.setattr(engine, "run_task", _flaky_block)
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _green(), _green())
    order = _spy_rechecks(monkeypatch)

    await engine.work("build it", context=context, planner=planner, ledger=ledger)

    assert ledger.get("t2").unblocks == ""
    assert order == [("t2", engine.LAYA_RERUN), ("t1", "t2")]
    assert ledger.get("t2").status is TaskStatus.DONE
    assert ledger.get("t1").status is TaskStatus.DONE
    assert ledger.get("t1").rechecks == ("after t2: passed",)
    assert "blocked" not in reasons, "laya's recovery skipped the planner"


async def test_a_cancel_mid_sweep_keeps_the_recheck_before_it(monkeypatch, context):
    """The ledger is saved after each re-check of a sweep, not once after it. A
    Ctrl-C during t2's re-check keeps t1's pass on disk and leaves t2 as it was
    (call 13): nothing in run_loop or work() saves after the cancel."""
    gates = [_green()]

    async def gate_then_cancel(task, context):
        if not gates:
            raise asyncio.CancelledError
        return gates.pop(0)

    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1", "t2"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    monkeypatch.setattr(engine, "_verify", gate_then_cancel)
    context.failure_baseline = _STALE
    ledger = Ledger()

    result = await run_loop(
        "build it", context=context, planner=_stale_planner(initial=("a", "b")), ledger=ledger
    )

    assert result.message.startswith("Cancelled")
    saved = Ledger.load(context.paths.ledger_json)
    assert saved.get("t3").status is TaskStatus.DONE
    assert saved.get("t1").status is TaskStatus.DONE
    assert saved.get("t1").rechecks == ("after t3: passed",)
    assert saved.get("t2").status is TaskStatus.BLOCKED
    assert saved.get("t2").note == "t2 blocked: the same failure twice"
    assert saved.get("t2").rechecks == ()


async def test_the_sweep_follows_ledger_order_not_id_order(monkeypatch, context):
    """Call 2: "in ledger order" is the list's order. A blocked consult's task is
    inserted ahead of the first PENDING one (Ledger.add), so t3 sits before t2
    and the sweep re-checks t1, t3, t2."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1", "t2", "t3"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, *(_red(Finding("a.py", 3, "bad")) for _ in range(3)))
    order = _spy_rechecks(monkeypatch)
    context.failure_baseline = _STALE
    ledger = Ledger()

    await run_loop(
        "build it",
        context=context,
        planner=_stale_planner(initial=("a", "b"), blocked={"t1": ["fix t1"]}),
        ledger=ledger,
    )

    assert [task.id for task in ledger.tasks] == ["t1", "t3", "t2", "t4"]
    assert ledger.get("t4").unblocks == ""
    assert order == [("t1", "t4"), ("t3", "t4"), ("t2", "t4")]


async def test_a_task_that_passes_in_a_sweep_is_walked_on_from_after_the_rest_of_it(
    monkeypatch, context
):
    """Breadth first: t2, a stale-consult task, passes in t4's sweep, and is
    walked on from only after the rest of that sweep. So t3 is re-checked once,
    after t4, and t2's own sweep then skips t1 and t3, both already judged.
    Three gates: `_gates` raises on a fourth."""
    monkeypatch.setattr(engine, "run_task", _scripted(blocked={"t1", "t2", "t3"}))
    monkeypatch.setattr(engine, "review_once", _noop)
    _gates(monkeypatch, _red(Finding("a.py", 3, "bad")), _green(), _red(Finding("a.py", 3, "bad")))
    order = _spy_rechecks(monkeypatch)
    context.failure_baseline = _STALE
    ledger = Ledger()

    await run_loop(
        "build it",
        context=context,
        planner=_stale_planner(stale=("fix one", "fix two", "fix three")),
        ledger=ledger,
    )

    assert [task.id for task in ledger.tasks] == ["t1", "t2", "t3", "t4"]
    assert (ledger.get("t2").fixes, ledger.get("t2").unblocks) == (tuple(sorted(_STALE)), "")
    assert order == [("t1", "t4"), ("t2", "t4"), ("t3", "t4")]
    assert ledger.get("t2").status is TaskStatus.DONE
    assert ledger.get("t2").note.startswith("recovered by t4: its own gate now passes.")
    assert ledger.get("t3").rechecks == ("after t4: still failing: a.py:3",)
    assert ledger.get("t1").rechecks == ("after t4: still failing: a.py:3",)
