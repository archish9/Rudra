"""OPEN-189: a `DONE` with an empty ledger is a failed plan, not a plan.

Splits the one `ledger_empty` re-consult message into two cases -- a plan
that finished and a plan that never happened -- so a run whose `breakdown`
stage planned zero tasks is told the truth and fed its own blocker back,
instead of being handed the `DONE` sentinel that ends the run.
"""

from __future__ import annotations

import json

import pytest
from rich.console import Console

from rudra.agent import planner_agent
from rudra.agent.planner_agent import _reconsult_message, consult_planner
from rudra.loop.ledger import Ledger, TaskStatus
from rudra.loop.tools import NEVER_PLANNED_RECOVERY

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
    return _reconsult_message(reason, request="build a web API", ledger=Ledger(), feedback=feedback)


@pytest.fixture
def captured(monkeypatch):
    calls: list[dict] = []

    async def fake_turn(
        agent, message, *, thread_id, gate, console, trace=None, usage=None, telemetry=None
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
