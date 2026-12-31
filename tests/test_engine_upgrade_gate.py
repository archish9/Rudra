"""The upgrade guard gate in run_task: block before the coder, override, supersede."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from rich.console import Console

from rudra.context.usage import RunUsage
from rudra.loop import engine
from rudra.loop.engine import LoopContext, Outcome, run_task
from rudra.loop.ledger import Ledger, TaskStatus
from rudra.memory.kg import ProjectKG
from rudra.state.paths import rudra_paths
from rudra.subagents import SubagentResult
from rudra.verify.result import PASSED, StageResult, VerifyReport


@dataclass
class _Agent:
    max_fix_attempts: int = 3
    verbose: bool = False


@dataclass
class _Tools:
    test_timeout: int = 600
    proceed_known_bad: bool = False


@dataclass
class _Perms:
    mode: str = "ask"


@dataclass
class _Cfg:
    agent: _Agent = field(default_factory=_Agent)
    tools: _Tools = field(default_factory=_Tools)
    permissions: _Perms = field(default_factory=_Perms)
    models: dict = field(default_factory=dict)


@dataclass
class _Subagents:
    gate: object = None
    session_id: str = "s1"


def kg_with_adverse(tmp_path, package: str, version: str) -> ProjectKG:
    kg = ProjectKG(str(tmp_path / "palace"))
    kg.record_adverse_upgrade(
        package, version, run_id="oldrun", reason="broke 4 tests", when="2026-10-02"
    )
    return kg


def loop_context(tmp_path, *, kg=None, mode="ask", proceed=False) -> LoopContext:
    return LoopContext(
        subagents=_Subagents(),
        project_path=tmp_path,
        console=Console(quiet=True),
        cfg=_Cfg(permissions=_Perms(mode), tools=_Tools(proceed_known_bad=proceed)),
        paths=rudra_paths(tmp_path),
        usage=RunUsage(),
        kg=kg,
    )


@pytest.fixture
def dispatched(monkeypatch):
    calls: list[str] = []

    async def coder(name, prompt, *, context, thread_id=None):
        calls.append(name)
        return SubagentResult(name=name, text="wrote it", ok=True)

    monkeypatch.setattr(engine, "run_subagent", coder)
    monkeypatch.setattr(engine, "git_snapshot", lambda ctx: frozenset())
    monkeypatch.setattr(engine, "changed_since", lambda ctx, before: ("requirements.txt",))

    def passing(*args, **kwargs):
        return VerifyReport.from_stages([StageResult(name="test", outcome=PASSED, blocking=True)])

    monkeypatch.setattr(engine, "verify_project", passing)
    return calls


def answer(value: bool):
    async def resolve(decision, context):
        return value

    return resolve


async def run_upgrade(ctx):
    ledger = Ledger()
    ledger.request = "upgrade flask to 3.0"
    task = ledger.add("Update requirements.txt: change flask==2.2.5 to flask==3.0.x")
    outcome = await run_task(task, ledger, context=ctx)
    return outcome, task


async def test_known_bad_blocks_before_any_coder_dispatch(tmp_path, monkeypatch, dispatched):
    ctx = loop_context(tmp_path, kg=kg_with_adverse(tmp_path, "flask", "3.0"))
    monkeypatch.setattr(engine, "resolve_known_bad", answer(False))
    outcome, task = await run_upgrade(ctx)
    assert outcome is Outcome.BLOCKED and dispatched == []
    assert task.status is TaskStatus.BLOCKED
    assert "oldrun" in task.note
    assert ctx.usage.per_role["coder"].upgrade_guards_fired == 1
    assert ctx.usage.per_role["coder"].upgrade_overrides == 0


async def test_a_known_bad_block_still_records_what_the_task_began_with(
    tmp_path, monkeypatch, dispatched
):
    """OPEN-259 D1: the consult after a block reads the blocked task's
    `start_failures`. The upgrade guard blocks before any coder dispatch, and
    the task still records what was failing when it began, sorted."""
    ctx = loop_context(tmp_path, kg=kg_with_adverse(tmp_path, "flask", "3.0"))
    ctx.failure_baseline = frozenset({"tests/test_web.py:7", "app.py:2"})
    monkeypatch.setattr(engine, "resolve_known_bad", answer(False))
    outcome, task = await run_upgrade(ctx)
    assert outcome is Outcome.BLOCKED and dispatched == []
    assert task.start_failures == ("app.py:2", "tests/test_web.py:7")


async def test_override_proceeds_and_supersedes_on_pass(tmp_path, monkeypatch, dispatched):
    kg = kg_with_adverse(tmp_path, "flask", "3.0")
    ctx = loop_context(tmp_path, kg=kg)
    monkeypatch.setattr(engine, "resolve_known_bad", answer(True))
    outcome, _ = await run_upgrade(ctx)
    assert outcome is Outcome.DONE and dispatched
    assert kg.adverse_upgrades("flask") == []
    slot = ctx.usage.per_role["coder"]
    assert slot.upgrade_overrides == 1 and slot.kg_edges_written == 1


async def test_auto_mode_blocks_without_flag(tmp_path, dispatched):
    ctx = loop_context(tmp_path, kg=kg_with_adverse(tmp_path, "flask", "3.0"), mode="auto")
    outcome, _ = await run_upgrade(ctx)
    assert outcome is Outcome.BLOCKED and dispatched == []


async def test_auto_mode_proceeds_with_flag(tmp_path, dispatched):
    ctx = loop_context(
        tmp_path, kg=kg_with_adverse(tmp_path, "flask", "3.0"), mode="auto", proceed=True
    )
    outcome, _ = await run_upgrade(ctx)
    assert outcome is Outcome.DONE


async def test_non_upgrade_request_never_gates(tmp_path, dispatched):
    """A rephrased-looking description alone is not intent: the request decides."""
    ctx = loop_context(tmp_path, kg=kg_with_adverse(tmp_path, "flask", "3.0"))
    ledger = Ledger()
    ledger.request = "add a health endpoint"
    task = ledger.add("Upgrade flask to 3.0")
    assert await run_task(task, ledger, context=ctx) is Outcome.DONE


async def test_guard_reads_the_request_not_the_subtask_description(
    tmp_path, monkeypatch, dispatched
):
    """The live gap: the planner rephrases the request into subtasks."""
    ctx = loop_context(tmp_path, kg=kg_with_adverse(tmp_path, "flask", "3.0"))
    monkeypatch.setattr(engine, "resolve_known_bad", answer(False))
    ledger = Ledger()
    ledger.request = "upgrade flask to 3.0"
    task = ledger.add("Replace flask.Markup with markupsafe.Markup in app.py")
    outcome = await run_task(task, ledger, context=ctx)
    assert outcome is Outcome.BLOCKED and dispatched == []


async def test_empty_graph_never_gates(tmp_path, dispatched):
    ctx = loop_context(tmp_path, kg=ProjectKG(str(tmp_path / "palace")))
    outcome, _ = await run_upgrade(ctx)
    assert outcome is Outcome.DONE
    assert "coder" not in ctx.usage.per_role


async def test_no_kg_never_gates(tmp_path, dispatched):
    outcome, _ = await run_upgrade(loop_context(tmp_path, kg=None))
    assert outcome is Outcome.DONE


async def test_unanswered_prompt_declines(tmp_path, monkeypatch):
    """Attended, EOF/no answer is a decline, never a proceed."""
    from rudra.loop.upgrade_guard import evaluate_guard

    monkeypatch.setattr("rudra.permissions.stdin_is_interactive", lambda: True)

    def cancelled(state, *, console, **kw):
        from rudra.ui import Cancelled

        return Cancelled()

    monkeypatch.setattr("rudra.ui.prompt.ask", cancelled)
    kg = kg_with_adverse(tmp_path, "flask", "3.0")
    ctx = loop_context(tmp_path, kg=kg, proceed=True)  # flag must not leak into ask mode
    decision = evaluate_guard(
        engine.detect_upgrade_intent("Upgrade flask to 3.0", {}), kg.adverse_upgrades("flask")
    )
    assert await engine.resolve_known_bad(decision, ctx) is False


async def test_guard_fails_open_when_detection_raises(tmp_path, monkeypatch, dispatched):
    ctx = loop_context(tmp_path, kg=kg_with_adverse(tmp_path, "flask", "3.0"))

    def boom(*args, **kwargs):
        raise RuntimeError("pathological input")

    monkeypatch.setattr(engine, "detect_upgrade_intent", boom)
    outcome, _ = await run_upgrade(ctx)
    assert outcome is Outcome.DONE and dispatched


async def test_attended_proceed_choice_returns_true(tmp_path, monkeypatch):
    from rudra.loop.upgrade_guard import detect_upgrade_intent, evaluate_guard
    from rudra.ui import Chosen

    monkeypatch.setattr("rudra.permissions.stdin_is_interactive", lambda: True)
    monkeypatch.setattr(
        "rudra.ui.prompt.ask", lambda state, *, console, **kw: Chosen(values=("proceed",))
    )
    kg = kg_with_adverse(tmp_path, "flask", "3.0")
    decision = evaluate_guard(
        detect_upgrade_intent("Upgrade flask to 3.0", {}), kg.adverse_upgrades("flask")
    )
    assert await engine.resolve_known_bad(decision, loop_context(tmp_path, kg=kg)) is True


async def test_inherited_verdict_does_not_supersede(tmp_path, monkeypatch, dispatched):
    from rudra.loop.regressions import INHERITED

    kg = kg_with_adverse(tmp_path, "flask", "3.0")
    ctx = loop_context(tmp_path, kg=kg)
    monkeypatch.setattr(engine, "resolve_known_bad", answer(True))
    monkeypatch.setattr(engine, "verdict_for", lambda report, inherited: INHERITED)
    outcome, _ = await run_upgrade(ctx)
    assert outcome is Outcome.DONE
    assert len(kg.adverse_upgrades("flask")) == 1
    assert "coder" in ctx.usage.per_role
    assert ctx.usage.per_role["coder"].kg_edges_written == 0


async def test_passed_without_manifest_change_does_not_supersede(tmp_path, monkeypatch, dispatched):
    kg = kg_with_adverse(tmp_path, "flask", "3.0")
    ctx = loop_context(tmp_path, kg=kg)
    monkeypatch.setattr(engine, "resolve_known_bad", answer(True))
    monkeypatch.setattr(engine, "changed_since", lambda ctx, before: ("app.py",))
    outcome, _ = await run_upgrade(ctx)
    assert outcome is Outcome.DONE
    assert len(kg.adverse_upgrades("flask")) == 1
