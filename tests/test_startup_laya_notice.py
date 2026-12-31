"""A laya that is installed but does not load says so, in the run's own log (OPEN-281).

On Linux laya failed to load on every run and nothing said so: the error went
to a DEBUG line and the engine quietly answered every question as unavailable.
A failed load is now a console warning and a `decide-load` NOTICE, which the
debug log records (CLAUDE.md §8a: the folder a user sends must hold it).
"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def hermetic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from rudra.config.loader import reset_config

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("rudra.agent.main_agent.resolve_endpoint_hints", lambda cfg, **_k: {})
    reset_config()
    (tmp_path / ".rudra").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".rudra" / "config.toml").write_text(
        '[permissions]\nmode = "auto"\n', encoding="utf-8"
    )
    yield tmp_path
    reset_config()


def _debug_log(project: Path) -> str:
    logs = sorted((project / ".rudra" / "run" / "logs").glob("debug-*.jsonl"))
    assert logs, "no debug log was written"
    return logs[-1].read_text(encoding="utf-8")


async def test_a_failed_load_is_a_notice_in_the_debug_log(
    hermetic: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rudra.agent.main_agent import create_main_agent

    monkeypatch.setattr(
        "rudra.decide.engine.select_backend_with_reason",
        lambda cfg: (None, "torch: RuntimeError: weights missing"),
    )
    agent = await create_main_agent(hermetic, "task")
    try:
        content = _debug_log(hermetic)
        assert '"name": "decide-load"' in content
        assert "weights missing" in content
    finally:
        await agent.close()


async def test_nothing_failed_means_no_notice(
    hermetic: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rudra.agent.main_agent import create_main_agent

    monkeypatch.setattr("rudra.decide.engine.select_backend_with_reason", lambda cfg: (None, None))
    agent = await create_main_agent(hermetic, "task")
    try:
        assert '"name": "decide-load"' not in _debug_log(hermetic)
    finally:
        await agent.close()
