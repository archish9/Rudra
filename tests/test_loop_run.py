"""The outer loop: when the planner is consulted, and when the run stops."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from rich.console import Console

from rudra.loop import engine
from rudra.loop.engine import LoopContext, Outcome, run_loop
from rudra.loop.ledger import Ledger, TaskStatus
from rudra.state.paths import rudra_paths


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
