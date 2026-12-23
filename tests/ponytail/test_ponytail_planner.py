"""The planner's ponytail blocks (OPEN-216, design §5.6-§5.7).

Full adds the architect's ladder and never-cut list. Ultra adds, on top, the
clarify stage questioning the request -- and only where the stage can ask. An
unattended clarify keeps every part of the request (anti-goal A2).
"""

from __future__ import annotations

import pytest
from rich.console import Console

from rudra.agent.planner_agent import build_planner_prompt, create_planner_agent


@pytest.fixture
def coded_defaults(tmp_path, monkeypatch):
    """get_config() reads the shipped defaults (ollama, no network), not the
    developer's .env -- same as tests/agent/test_planner_prompt_split.py."""
    from rudra.config import reset_config

    monkeypatch.chdir(tmp_path)
    reset_config()
    yield
    reset_config()


def _p(stage, level, can_ask=True):
    return build_planner_prompt(
        "R",
        "/p",
        None,
        stage=stage,
        can_ask=can_ask,
        max_questions=5,
        stable_head=True,
        ponytail=level,
    )


@pytest.mark.parametrize("level", ["full", "ultra"])
def test_the_architect_gets_the_ladder_and_the_never_cut_list(level):
    p = _p("architect", level)
    assert "a dependency already installed" in p and "Never cut from the design" in p


def test_full_and_ultra_differ_only_in_clarify():
    for stage in ("architect", "breakdown"):
        for ask in (True, False):
            assert _p(stage, "full", ask) == _p(stage, "ultra", ask)
    for ask in (True, False):
        assert _p("clarify", "full", ask) == _p("clarify", "off", ask)
        assert _p("clarify", "ultra", ask) != _p("clarify", "full", ask)


def test_ultra_can_ask_questions_the_request_inside_the_budget():
    p = _p("clarify", "ultra", can_ask=True)
    assert "Question the request" in p and "same question budget" in p


def test_unattended_ultra_never_drops_a_part():
    p = _p("clarify", "ultra", can_ask=False)
    assert "stays in scope" in p and "Never drop a part" in p
    assert "Question the request" not in p


@pytest.mark.parametrize(
    "stage, phrase",
    [("clarify", "Question the request"), ("architect", "Never cut from the design")],
)
def test_create_planner_agent_applies_the_shipped_default(
    tmp_path, monkeypatch, coded_defaults, stage, phrase
):
    """The real build path reads `[agent] ponytail` (default ultra) -- a misspelt
    attribute path would silently fall back to "off"."""
    captured: dict = {}

    def fake_create_deep_agent(**call):
        captured.update(call)
        return object()

    monkeypatch.setattr("rudra.agent.planner_agent.create_deep_agent", fake_create_deep_agent)
    (tmp_path / "app.py").write_text("x = 1\n")
    create_planner_agent(
        task="build a web API",
        project_path=tmp_path,
        filesystem_backend=object(),
        checkpointer=None,
        console=Console(quiet=True),
        stage=stage,
        turn_blocks_out=[],
    )
    assert phrase in captured["system_prompt"]


def test_ultra_pushback_keeps_a_part_nobody_answered():
    """OPEN-221 (anti-goal A2): ask_user returns `(no answer)` for a skipped
    question and `not asked` past the budget; neither may read as a cut."""
    flat = " ".join(_p("clarify", "ultra", can_ask=True).split())
    assert "stays in scope unless the user's own answer cuts it" in flat
    assert "No answer, or a question the budget did not reach, keeps it" in flat


def test_ultra_pushback_does_not_contradict_ask_user():
    """ask_user's description: every answer is recorded as a fact automatically --
    do not call record_fact for it (tools/interaction_tools.py)."""
    flat = " ".join(_p("clarify", "ultra", can_ask=True).split())
    assert "Record the answer as a fact" not in flat
    assert "ask_user records each answer for you" in flat
