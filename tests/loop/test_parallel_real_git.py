"""run_parallel_batch against a REAL repository: Rudra's own state never merges.

test_parallel_scheduler.py fakes git, so it cannot see what `git add -A` stages.
Here the git ops are real (`rudra.git.core`), and only the model is faked: each
task's run_task writes its own file into its worktree, plus the
`.rudra/run/logs/verify.log` a real gate leaves there. The integration check
rewrites the MAIN tree's verify.log, as `run_main_gate` does.

The repository never committed `.rudra/.gitignore`, the state after
`rudra init` (git/core.py::is_clean says so), so nothing in a worktree tells
git to ignore Rudra's logs (OPEN-250).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from rich.console import Console

from rudra.config.loader import build_config
from rudra.context.usage import RunUsage
from rudra.git import core
from rudra.loop.engine import LoopContext, Outcome
from rudra.loop.ledger import Ledger, Task, TaskStatus
from rudra.loop.parallel import run_parallel_batch
from rudra.state.paths import ensure_layout, rudra_paths
from rudra.subagents import SubagentContext
from tests.conftest_git import AutoGate, make_repo


def _verify_log(root: Path) -> Path:
    return root / ".rudra" / "run" / "logs" / "verify.log"


async def test_siblings_merge_and_rudras_own_state_never_does(tmp_path: Path) -> None:
    main = tmp_path / "main"
    main.mkdir()
    make_repo(main)
    ensure_layout(main)  # `.rudra/.gitignore` exists in main, untracked
    worktrees = tmp_path / "worktrees"
    worktrees.mkdir()

    console = Console(quiet=True)
    cfg = build_config(tmp_path)
    gate = AutoGate(tmp_path)
    usage = RunUsage()
    subagents = SubagentContext(
        project_path=main,
        backend=None,
        gate=gate,
        console=console,
        cfg=cfg,
        session_id="sess",
        usage=usage,
    )
    context = LoopContext(
        subagents=subagents,
        project_path=main,
        console=console,
        cfg=cfg,
        paths=rudra_paths(main),
        usage=usage,
    )

    async def run_task(task: Task, ledger: Ledger, *, context: LoopContext) -> Outcome:
        root = Path(context.project_path)
        if task.id != "t3":  # t3 is a no-op DONE: the gate ran, no file changed
            (root / f"{task.id}.py").write_text("x = 1\n", encoding="utf-8")
        log = _verify_log(root)
        log.parent.mkdir(parents=True, exist_ok=True)
        # A real gate names the worktree's own path, so siblings' logs differ.
        log.write_text(f"command: {root}/.venv/bin/python -m pytest\n", encoding="utf-8")
        task.status = TaskStatus.DONE
        return Outcome.DONE

    def integration_gate(task: Task) -> bool:
        _verify_log(main).write_text(f"integration gate after {task.id}\n", encoding="utf-8")
        return True

    frontier = [Task(id=i, description=f"do {i}") for i in ("t1", "t2", "t3")]
    await run_parallel_batch(
        frontier,
        context=context,
        ledger=Ledger(tasks=list(frontier)),
        base_baseline=frozenset(),
        baseline_failed=False,
        make_worktree=lambda task: worktrees / task.id,
        reroot=lambda path: (None, gate),
        run_task=run_task,
        git_ops=core,
        after_merge_check=integration_gate,
        console=console,
        cfg=cfg,
    )

    assert [(t.id, t.status, t.redo_reasons) for t in frontier] == [
        ("t1", TaskStatus.DONE, ()),
        ("t2", TaskStatus.DONE, ()),
        ("t3", TaskStatus.DONE, ()),
    ]
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=main, capture_output=True, text=True, check=True
    ).stdout.split()
    assert tracked == ["a.txt", "t1.py", "t2.py"]
    assert _verify_log(main).read_text(encoding="utf-8") == "integration gate after t2\n"
