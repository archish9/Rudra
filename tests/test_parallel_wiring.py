"""create_main_agent wires the three worktree-parallel factories (Task 9b).

The factories are ALWAYS set; `_should_parallelize` keeps the path dormant for
a cap-1 endpoint (today's default), so wiring them must not change serial
behaviour. These tests build a real agent (hermetically -- no network, no
model, no git) and check the factories are callable, that worktrees land
OUTSIDE the project, that run_main_gate never raises, and that a cap-1 config
still refuses to parallelize.
"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def wired(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project whose XDG state base is a SIBLING, so worktrees are outside it.

    Unlike test_startup_batching's fixture (which nests XDG_STATE_HOME inside
    the project), the worktrees root must be outside the project tree -- so the
    project and the state home are separate directories here, as they are in a
    real install (`~/.local/state` vs. the repo).
    """
    from rudra.config.loader import reset_config

    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    reset_config()
    (project / ".rudra").mkdir(parents=True, exist_ok=True)
    (project / ".rudra" / "config.toml").write_text(
        '[permissions]\nmode = "auto"\n', encoding="utf-8"
    )
    yield project
    reset_config()


async def test_factories_set_and_callable(wired: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from deepagents.backends.composite import CompositeBackend

    from rudra.agent.main_agent import create_main_agent
    from rudra.loop.ledger import Task

    # Hermetic: no startup hint probe.
    monkeypatch.setattr("rudra.agent.main_agent.resolve_endpoint_hints", lambda cfg, **_k: {})

    agent = await create_main_agent(wired, "task")
    try:
        ctx = agent._loop_context

        # All three are wired -- not None.
        assert callable(ctx.reroot)
        assert callable(ctx.make_worktree)
        assert callable(ctx.run_main_gate)

        # make_worktree: a leaf OUTSIDE the project, parent made, leaf NOT made.
        wt = ctx.make_worktree(Task(id="t1", description="x"))
        assert not wt.is_relative_to(wired.resolve())
        assert wt.parent.exists()
        assert not wt.exists()

        # run_main_gate: a frozenset, never raising.
        keys = ctx.run_main_gate()
        assert isinstance(keys, frozenset)

        # reroot: a (backend, gate) tuple rooted at the worktree, sharing the
        # main gate's grants object (one policy; only the root differs).
        wt_dir = wired.parent / "wt-sample"
        backend, gate = ctx.reroot(wt_dir)
        assert isinstance(backend, CompositeBackend)
        assert Path(backend.default.cwd) == wt_dir.resolve()
        assert gate.grants is agent.gate.grants
    finally:
        await agent.close()


async def test_cap_one_stays_serial(wired: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from rudra.agent.main_agent import create_main_agent
    from rudra.loop.engine import _should_parallelize, effective_fanout

    # No batching hint -> every endpoint reads as 1.
    monkeypatch.setattr("rudra.agent.main_agent.resolve_endpoint_hints", lambda cfg, **_k: {})

    agent = await create_main_agent(wired, "task")
    try:
        ctx = agent._loop_context
        # Factories are wired, but the fan-out is 1, so the parallel path is
        # dormant -- the serial body runs exactly as before.
        assert effective_fanout(ctx) == 1
        assert _should_parallelize(ctx) is False
    finally:
        await agent.close()


async def test_both_gates_stamp_the_runs_session_id(
    wired: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from rudra.agent.main_agent import create_main_agent
    from rudra.permissions.rules import Decision

    monkeypatch.setattr("rudra.agent.main_agent.resolve_endpoint_hints", lambda cfg, **_k: {})
    agent = await create_main_agent(wired, "task")
    try:
        _, wt_gate = agent._loop_context.reroot(wired.parent / "wt-sample")
        for gate in (agent.gate, wt_gate):
            gate.audit.record(
                "write_file",
                "a.py",
                Decision("allow", None, "mode-default"),
                mode="auto",
                outcome="allow",
            )
            last = gate.audit.path.read_text(encoding="utf-8").splitlines()[-1]
            assert json.loads(last)["run"] == agent.session_id
    finally:
        await agent.close()


class _ToolCall:
    """The one field RudraPermissionMiddleware reads off an allowed call."""

    def __init__(self, name: str, args: dict) -> None:
        self.tool_call = {"name": name, "args": args, "id": "call-1"}


async def test_a_worktree_gates_decisions_outlive_the_worktree(
    wired: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OPEN-232: a parallel task's gated calls land in the PROJECT's log.

    A worktree sits outside the project and is deleted by `git worktree
    remove --force` after the batch. A gate that kept its log under its own
    root lost every line with it, so `rudra audit` never saw what a parallel
    task was allowed or refused. Real repo, real worktree, the real `reroot`;
    both of the gate's writers are driven: `run_gated` (through `gate.audit`)
    and the middleware (which holds its own reference to the log).
    """
    import json
    import sys

    from rich.console import Console

    from rudra.agent.main_agent import create_main_agent
    from rudra.config.loader import reset_config
    from rudra.git.core import worktree_add, worktree_remove
    from rudra.loop.ledger import Task
    from rudra.shell.runner import run_gated
    from tests.conftest_git import make_repo

    (wired / ".rudra" / "config.toml").write_text(
        '[permissions]\nmode = "auto"\n[tools]\nshell_in_auto = true\n', encoding="utf-8"
    )
    reset_config()
    make_repo(wired)
    monkeypatch.setattr("rudra.agent.main_agent.resolve_endpoint_hints", lambda cfg, **_k: {})

    agent = await create_main_agent(wired, "task")
    try:
        ctx = agent._loop_context
        quiet = Console(quiet=True)
        worktree = ctx.make_worktree(Task(id="t1", description="x"))
        assert worktree_add(wired, worktree, gate=agent.gate, console=quiet, cfg=ctx.cfg)

        _, wt_gate = ctx.reroot(worktree)
        ran = run_gated(
            [sys.executable, "-c", "pass"], cwd=worktree, gate=wt_gate, console=quiet, timeout=30
        )
        assert ran.ok
        wt_gate.middleware.wrap_tool_call(
            _ToolCall("write_file", {"file_path": "/b.py", "content": "x"}), lambda request: "ran"
        )

        assert worktree_remove(wired, worktree, gate=agent.gate, console=quiet, cfg=ctx.cfg)
        assert not worktree.exists()

        log = wired / ".rudra" / "run" / "logs" / "permissions.jsonl"
        lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        executed = [line for line in lines if line["arg"].endswith(" -c pass")]
        written = [line for line in lines if line["tool"] == "write_file"]
        assert [(line["tool"], line["decision"]) for line in executed] == [("execute", "allow")]
        assert [(line["arg"], line["decision"]) for line in written] == [("/b.py", "allow")]
        assert {line["run"] for line in executed + written} == {agent.session_id}
    finally:
        await agent.close()
