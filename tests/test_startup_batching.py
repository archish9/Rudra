from __future__ import annotations

from pathlib import Path

import pytest

BASE = "http://localhost:8000/v1"


@pytest.fixture
def hermetic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from rudra.config.loader import reset_config

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    reset_config()
    (tmp_path / ".rudra").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".rudra" / "config.toml").write_text(
        '[permissions]\nmode = "auto"\n', encoding="utf-8"
    )
    yield tmp_path
    reset_config()


async def test_contexts_carry_limiter(hermetic: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from rudra.agent.main_agent import create_main_agent
    from rudra.llm.batching import EndpointHints

    calls: list[object] = []

    def fake(cfg, **_kw):
        calls.append(cfg)
        return {BASE: EndpointHints(concurrency=3, answered=True)}

    monkeypatch.setattr("rudra.agent.main_agent.resolve_endpoint_hints", fake)
    agent = await create_main_agent(hermetic, "task")
    try:
        loop_limiter = agent._loop_context.limiter
        assert loop_limiter.limit_for(BASE) == 3
        assert agent._loop_context.subagents.limiter is loop_limiter
        assert len(calls) == 1
    finally:
        await agent.close()


async def test_the_window_warning_reaches_the_debug_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A role over 75% of its server's ceiling emits a `window` NOTICE to disk.

    §8a failure shape 1: a warning known at run start that reaches only the
    console never answers a user who sends their logs. The notice must be
    recorded in `debug-<id>.jsonl`, not just printed (OPEN-188 live step 4).
    """
    from rudra.agent.main_agent import create_main_agent
    from rudra.config.loader import reset_config
    from rudra.llm.batching import EndpointHints

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    reset_config()
    (tmp_path / ".rudra").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".rudra" / "config.toml").write_text(
        f"[model.default]\n"
        f'provider = "vaayu"\n'
        f'base_url = "{BASE}"\n'
        f'model = "m"\n'
        f"context_tokens = 32768\n"
        f'[permissions]\nmode = "auto"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "rudra.agent.main_agent.resolve_endpoint_hints",
        lambda cfg, **_k: {
            BASE: EndpointHints(
                concurrency=1,
                max_seq_len=32768,
                ceiling_source="data.0.max_seq_len",
                answered=True,
            )
        },
    )
    agent = await create_main_agent(tmp_path, "task")
    try:
        logs = sorted((tmp_path / ".rudra" / "run" / "logs").glob("debug-*.jsonl"))
        assert logs, "no debug log was written"
        content = logs[-1].read_text(encoding="utf-8")
        assert '"name": "window"' in content
        assert "24,576" in content
    finally:
        await agent.close()
        reset_config()
