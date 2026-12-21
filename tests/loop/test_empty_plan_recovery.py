"""OPEN-189: a `DONE` with an empty ledger is a failed plan, not a plan.

Splits the one `ledger_empty` re-consult message into two cases -- a plan
that finished and a plan that never happened -- so a run whose `breakdown`
stage planned zero tasks is told the truth and fed its own blocker back,
instead of being handed the `DONE` sentinel that ends the run.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import pytest
from rich.console import Console

from rudra.agent import planner_agent
from rudra.agent.planner_agent import _reconsult_message, consult_planner
from rudra.loop import engine
from rudra.loop.engine import LoopContext, Outcome, run_loop
from rudra.loop.ledger import Ledger, TaskStatus
from rudra.loop.tools import NEVER_PLANNED_RECOVERY
from rudra.state.paths import rudra_paths

# ---------------------------------------------------------------------------
# Task 1: the ledger can tell "finished" from "never planned"
# ---------------------------------------------------------------------------


def test_a_fresh_ledger_never_held_a_task():
    assert Ledger().ever_held_a_task() is False


def test_adding_a_task_sets_it():
    ledger = Ledger()
    ledger.add("write the thing")
    assert ledger.ever_held_a_task() is True


def test_dropping_every_task_does_not_unset_it():
    # There is no Ledger.drop(); dropping is the drop_task tool setting the
    # status to DROPPED (tools.py). A planned-then-retracted run is NOT a
    # never-planned run, so the flag is monotonic across the status change.
    ledger = Ledger()
    task = ledger.add("write the thing")
    task.status = TaskStatus.DROPPED
    assert ledger.ever_held_a_task() is True


def test_it_survives_a_save_and_load_round_trip(tmp_path):
    ledger = Ledger()
    ledger.add("write the thing")
    ledger.save(tmp_path / "ledger.json")
    assert Ledger.load(tmp_path / "ledger.json").ever_held_a_task() is True


def test_an_old_ledger_with_tasks_but_no_flag_infers_true(tmp_path):
    # A ledger.json written before the flag existed: --continue must read it.
    # The honest inference is len(tasks) > 0.
    path = tmp_path / "ledger.json"
    path.write_text(
        json.dumps({"tasks": [{"id": "t1", "description": "x", "status": "done"}]}),
        encoding="utf-8",
    )
    assert Ledger.load(path).ever_held_a_task() is True


def test_an_old_empty_ledger_with_no_flag_infers_false(tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps({"tasks": []}), encoding="utf-8")
    assert Ledger.load(path).ever_held_a_task() is False


# ---------------------------------------------------------------------------
# Task 2: the `never_planned` consult, and what it says
# ---------------------------------------------------------------------------


def _message_for(*, reason: str, feedback: str) -> str:
    """The exact text a breakdown re-consult would send, built purely."""
    return _reconsult_message(reason, ledger=Ledger(), feedback=feedback)


@pytest.fixture
def captured(monkeypatch):
    calls: list[dict] = []

    async def fake_turn(
        agent,
        message,
        *,
        thread_id,
        gate,
        console,
        trace=None,
        usage=None,
        telemetry=None,
        stream_tokens=None,
    ):
        calls.append({"message": message, "thread_id": thread_id})
        return True

    monkeypatch.setattr(planner_agent, "_stream_planner_turn", fake_turn)
    return calls


async def _consult(stage: str, **kwargs):
    await consult_planner(
        object(),
        Ledger(),
        "build a web API",
        stage=stage,
        gate=None,
        console=Console(quiet=True),
        session_id="sess",
        **kwargs,
    )


def test_never_planned_says_nothing_was_declared_not_that_work_finished():
    msg = _message_for(reason="never_planned", feedback="I cannot add any tasks")
    assert "Every task is finished" not in msg
    assert "no tasks" in msg.lower()


def test_never_planned_does_not_invite_the_done_sentinel():
    assert "reply DONE" not in _message_for(reason="never_planned", feedback="x")


def test_never_planned_carries_the_planners_own_words_verbatim():
    words = "the `mempalace__mempalace_search` tool is not available"
    assert words in _message_for(reason="never_planned", feedback=words)


def test_never_planned_says_the_subagents_hold_other_tools():
    msg = _message_for(reason="never_planned", feedback="x")
    assert NEVER_PLANNED_RECOVERY in msg


def test_an_empty_feedback_is_allowed_here_unlike_a_revision():
    # a planner that emitted no prose at all still needs the retry
    assert _message_for(reason="never_planned", feedback="") is not None


async def test_never_planned_on_a_non_breakdown_stage_raises(captured):
    with pytest.raises(ValueError):
        await _consult("clarify", reason="never_planned")


async def test_the_ledger_is_rendered_into_it_like_every_other_reconsult(captured):
    await _consult("breakdown", reason="never_planned", feedback="x")
    assert "The task ledger as it stands" in captured[0]["message"]


# ---------------------------------------------------------------------------
# Task 3: work() chooses the right reason, and the run says what happened
# ---------------------------------------------------------------------------


@dataclass
class _Cfg:
    agent: object = field(
        default_factory=lambda: type("A", (), {"max_fix_attempts": 3, "verbose": False})()
    )
    tools: object = field(default_factory=lambda: type("T", (), {"test_timeout": 600})())
    models: dict = field(default_factory=dict)


class _FakeTrace:
    """Collects the NOTICE names the run emits (role='rudra' etc.)."""

    def __init__(self):
        self.notices: list[str] = []

    def notice(self, text, *, role="rudra", name=""):
        # Store both so an assertion can match on either the name or the text.
        self.notices.append(f"{name}: {text}")


@dataclass
class _FakeSubagents:
    gate: object = None
    session_id: str = "s1"
    trace: object = None


def _make_context(tmp_path, *, trace=None, failure_baseline=frozenset()):
    return LoopContext(
        subagents=_FakeSubagents(trace=trace),
        project_path=tmp_path,
        console=Console(quiet=True),
        cfg=_Cfg(),
        paths=rudra_paths(tmp_path),
        failure_baseline=failure_baseline,
    )


class _ScriptedPlanner:
    """Records the reason of every breakdown consult; adds its scripted tasks."""

    def __init__(self, script):
        self.reasons: list[str] = []
        self.feedback: list[str] = []
        self.script = list(script)

    async def __call__(
        self, ledger, request, *, stage="breakdown", reason="initial", task=None, feedback=""
    ):
        if stage != "breakdown":
            return
        self.reasons.append(reason)
        self.feedback.append(feedback)
        if self.script:
            for description in self.script.pop(0):
                ledger.add(description)

    @property
    def reconsults(self) -> list[str]:
        return [r for r in self.reasons if r != "initial"]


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


async def test_a_ledger_that_never_held_a_task_gets_never_planned(monkeypatch, tmp_path):
    planner = _ScriptedPlanner([[], []])  # initial plans nothing; retry plans nothing
    monkeypatch.setattr(engine, "run_task", _outcomes())
    monkeypatch.setattr(engine, "review_once", _noop)
    await run_loop("do it", context=_make_context(tmp_path), planner=planner)
    assert planner.reconsults == ["never_planned"]


async def test_a_ledger_that_finished_its_tasks_still_gets_ledger_empty(monkeypatch, tmp_path):
    planner = _ScriptedPlanner([["a"], []])  # plans one, finishes it, re-consulted
    monkeypatch.setattr(engine, "run_task", _outcomes(Outcome.DONE))
    monkeypatch.setattr(engine, "review_once", _noop)
    await run_loop("do it", context=_make_context(tmp_path), planner=planner)
    assert planner.reconsults == ["ledger_empty"]


async def test_a_second_empty_answer_ends_the_run_and_does_not_loop(monkeypatch, tmp_path):
    planner = _ScriptedPlanner([[], []])  # the planner adds nothing on the retry either
    monkeypatch.setattr(engine, "run_task", _outcomes())
    monkeypatch.setattr(engine, "review_once", _noop)
    await run_loop("do it", context=_make_context(tmp_path), planner=planner)
    assert len(planner.reconsults) == 1


async def test_a_task_added_by_the_retry_is_actually_worked(monkeypatch, tmp_path):
    planner = _ScriptedPlanner([[], ["fix the thing"]])  # never-planned, retry adds work
    dispatched: list[str] = []

    async def fake_run_task(task, ledger, *, context):
        dispatched.append(task.id)
        task.status = TaskStatus.DONE
        task.attempts = 1
        return Outcome.DONE

    monkeypatch.setattr(engine, "run_task", fake_run_task)
    monkeypatch.setattr(engine, "review_once", _noop)
    await run_loop("do it", context=_make_context(tmp_path), planner=planner)
    assert dispatched == ["t1"]


async def test_a_run_that_planned_nothing_records_why(monkeypatch, tmp_path):
    planner = _ScriptedPlanner([[], []])
    trace = _FakeTrace()
    ledger = Ledger()
    monkeypatch.setattr(engine, "run_task", _outcomes())
    monkeypatch.setattr(engine, "review_once", _noop)
    await run_loop(
        "do it", context=_make_context(tmp_path, trace=trace), planner=planner, ledger=ledger
    )
    assert any("planned no tasks" in sentence for sentence in ledger.run_errors)
    assert any("never-planned" in n for n in trace.notices)


async def test_a_stale_red_suite_still_gets_stale_failures_first(monkeypatch, tmp_path):
    planner = _ScriptedPlanner([[], [], []])  # never plans a task
    monkeypatch.setattr(engine, "run_task", _outcomes())
    monkeypatch.setattr(engine, "review_once", _noop)
    context = _make_context(tmp_path, failure_baseline=frozenset({"tests/test_x.py:1"}))
    await run_loop("do it", context=context, planner=planner)
    assert planner.reconsults[0] == "stale_failures"
