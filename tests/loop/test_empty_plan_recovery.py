"""OPEN-189: a `DONE` with an empty ledger is a failed plan, not a plan.

Splits the one `ledger_empty` re-consult message into two cases -- a plan
that finished and a plan that never happened -- so a run whose `breakdown`
stage planned zero tasks is told the truth and fed its own blocker back,
instead of being handed the `DONE` sentinel that ends the run.
"""

from __future__ import annotations

import json

from rudra.loop.ledger import Ledger, TaskStatus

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
